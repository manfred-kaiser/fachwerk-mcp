# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`rename_symbol` and what it needs: the places of a definition, the clash check, the language-server rename and the scope-based rename.

Two modes. `symbol` (default) renames one definition and the uses that belong to it: first through the language server (`ty`, `textDocument/rename`, see
`fachwerk_mcp.lsp.operations`), whose edits are taken only when each one is exactly the old name replaced by the new one; without a usable server (or when its edits do
not fit) through the scopes of the syntax (`fachwerk_mcp.code.rename`, the assignment of `find_references`). `by_name` renames every identifier of that name in the Python
code. Either way the result is a plan per file that goes through the write gate **all or nothing** (`CodeGate.check_batch`) before anything is written.

Both modes change the code (identifiers) only. Occurrences in strings, comments, docstrings, templates and files outside the index are not touched; the answer says so and
names the `grep` that finds them.
"""

from __future__ import annotations

import ast
import keyword
import time
from typing import TYPE_CHECKING

from fachwerk_mcp.code.gate import UNAVAILABLE
from fachwerk_mcp.code.pyast import name_positions
from fachwerk_mcp.code.refs import RefTarget, Resolver
from fachwerk_mcp.code.rename import (
    apply_places,
    definition_places,
    refs_to_notes,
    scan_places,
    split_by_sureness,
)
from fachwerk_mcp.code.toolbox.helpers import ToolError, clip
from fachwerk_mcp.code.toolbox.previews import file_preview, preview_answer
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface
from fachwerk_mcp.lsp.client import LspUnavailableError
from fachwerk_mcp.lsp.hub import ROLE_TYPES
from fachwerk_mcp.lsp.models import Answer, WorkspaceEdit
from fachwerk_mcp.lsp.positions import apply_edits

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fachwerk_mcp.code.rename import Place

#: planned renames: path to (text before, text after, number of places)
type Changes = dict[str, tuple[str, str, int]]

#: most files a rename by name changes in one call
MAX_RENAME_FILES = 40
#: characters of the refusals of the gate that the answer of a blocked rename shows
BLOCKED_LIMIT = 1500
#: characters of the per-file reports in the answer
REPORTS_LIMIT = 3000
LEFTOVER_ROWS = 25
HOW_SERVER = " Only references to this definition (language server)."
HOW_SCOPES = " Only references to this definition (scopes of the syntax)."
HOW_NAME = " By name (every identifier of that name)."


class Renaming(ToolboxSurface):
    """`rename_symbol` and its helpers."""

    def rename_symbol(
        self,
        old_name: str,
        new_name: str,
        path: str = "",
        mode: str = "symbol",
    ) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Rename a definition and its references, all or nothing: every changed file passes the write gate, or nothing is written.

        Default mode `symbol`: only the references that belong to exactly this definition (the language server, else the scopes of the syntax), so a method is
        renamed together with its overrides and its calls, and a second function of the same name stays. `old_name` is a name, `Class.name` or `path.py:name`. Mode
        `by_name` renames every identifier of that name in the code (use it when the receiver cannot be told, or the name is defined several times and all should
        change). Only code is renamed: strings, comments, docstrings, templates and other files are not touched; the answer says so, search them with `grep`. A
        name that already exists in the same scope is refused.

        Args:
            old_name: the definition: `name`, `Class.name` or `path.py:name`
            new_name: the new name (a valid identifier that is no keyword)
            path: optional, limit the rename to this file or folder
            mode: symbol (this definition only) or by_name (every identifier of that name)

        """
        last = self._plain_name(old_name)
        if (
            not last.isidentifier()
            or not new_name.isidentifier()
            or keyword.iskeyword(new_name)
        ):
            return (
                "Both names must be valid identifiers, new_name must not be a keyword."
            )
        if path and "." in path.rstrip("/").rsplit("/", 1)[-1]:
            self._python_file(path, "rename_symbol")  # a file as scope must be Python
        if mode not in {"symbol", "by_name"}:
            return "mode is 'symbol' (only this definition) or 'by_name' (every identifier of that name)."
        if mode == "by_name":
            if old_name == new_name:
                return "The names are the same."
            return self._rename_by_name(old_name, new_name, path)
        return self._rename_symbol(old_name, new_name, path)

    @staticmethod
    def _plain_name(old_name: str) -> str:
        """Return the bare name of `path.py:Class.name#2`: `name`."""
        return old_name.rsplit(":", 1)[-1].rsplit(".", 1)[-1].partition("#")[0]

    # -- by name
    def _rename_by_name(self, old_name: str, new_name: str, path: str) -> str:
        """Rename every identifier of that name in the Python code (all or nothing): mode `by_name`."""
        prefix = self.files.rel(path) if path else ""
        prefix = "" if prefix == "." else prefix
        candidates = [
            rel
            for rel, record in sorted(self.index.files.items())
            if rel.startswith(prefix)
            and (
                old_name in record["uses"]
                or any(s["n"] == old_name for s in record["symbols"])
            )
        ]
        if len(candidates) > MAX_RENAME_FILES:
            return f"{old_name} occurs in {len(candidates)} files. Narrow it down with path."
        changes: Changes = {}
        problems: list[str] = []
        for rel in candidates:
            try:
                text = self.files.read(rel)
                positions = name_positions(text, old_name)
            except (ToolError, SyntaxError):
                continue
            if not positions:
                continue
            lines = text.splitlines(keepends=True)
            for line, col in reversed(positions):
                lines[line] = (
                    lines[line][:col] + new_name + lines[line][col + len(old_name) :]
                )
            new_text = "".join(lines)
            try:
                ast.parse(new_text)
            except SyntaxError:
                problems.append(rel)
                continue
            changes[rel] = (text, new_text, len(positions))
        if not changes:
            return f"No occurrence of {old_name} in the code." + (
                f" Skipped because the result would not be readable: {', '.join(problems)}."
                if problems
                else ""
            )
        return self._apply_rename(old_name, new_name, changes, HOW_NAME)

    def _apply_rename(
        self,
        old_name: str,
        new_name: str,
        changes: Changes,
        how: str,
        left: str = "",
    ) -> str:
        """Check the planned texts of a rename through the gate (all or nothing), write them and build the answer."""
        clashes = [rel for rel in changes if new_name in self.index.files[rel]["uses"]]
        total = sum(count for *_, count in changes.values())
        overview = (
            f"Renamed {old_name} -> {new_name}: {total} places in {len(changes)} files."
            + how
            + (
                f" Warning: {new_name} already occurs in {', '.join(clashes[:5])}."
                if clashes
                else ""
            )
        )
        batch = self.gate.check_batch(
            {rel: (old, new) for rel, (old, new, _count) in changes.items()},
        )
        blocked = [
            f"{rel}: {v.blocked}" for rel, v in batch.verdicts.items() if v.blocked
        ]
        if blocked:
            return "Nothing was renamed (all or nothing), the checks refuse:\n" + clip(
                "\n".join(blocked), BLOCKED_LIMIT
            )
        if self.preview:
            return clip(
                preview_answer(
                    f"Rename {old_name} -> {new_name}: {total} places in {len(changes)} files would change.{how}{left}",
                    *(
                        file_preview(rel, old, batch.verdicts[rel])
                        for rel, (old, _new, _count) in changes.items()
                    ),
                ),
                REPORTS_LIMIT,
            )
        reports = []
        history_mark = self._history_mark()
        for rel, (old, _new, _count) in changes.items():
            reports.append(
                self._commit(rel, old, batch.verdicts[rel], None, follow=False),
            )
        self._merge_history(history_mark)
        tail = self.follow_up(
            [
                (rel, sym["q"])
                for rel in changes
                for sym in self.index.files[rel]["symbols"]
                if sym["n"] == new_name
            ],
        )
        searched = self._plain_name(old_name)
        return (
            f"{overview} Strings, comments, docstrings, templates and files outside the index were left alone: check with grep for {searched}."
            + left
            + "\n"
            + clip("\n".join(reports), REPORTS_LIMIT)
            + (f"\n{tail}" if tail else "")
        )

    # -- by symbol
    def _rename_symbol(self, old_name: str, new_name: str, path: str) -> str:
        """Rename one definition and only the uses that belong to it: the language server first, else the scopes of the syntax."""
        try:
            targets = self._reference_targets(old_name)
        except ToolError:
            targets = self._attribute_targets(old_name)
        scope = self.files.rel(path) if path else ""
        if scope not in {"", "."}:
            targets = [t for t in targets if t.rel.startswith(scope)]
        if not targets:
            return f'No definition named {old_name} in the index. Only definitions can be renamed by symbol; to rename every identifier of that name use mode="by_name".'
        if len(targets) > 1:
            listing = "; ".join(f"{t.rel}:{t.qual}" for t in targets[:8])
            return f'{old_name} is ambiguous ({len(targets)} definitions): {listing}. Give old_name as Class.name or path.py:name, or use mode="by_name" for all.'
        target = targets[0]
        if target.name == new_name:
            return "The names are the same."
        clash = self._rename_clash(target, new_name)
        if clash:
            return clash
        changes, unavailable = self._rename_with_server(target, new_name)
        how = HOW_SERVER
        left = self._server_leftovers(target, changes) if changes is not None else ""
        if changes is None:
            changes, rows = self._rename_by_scopes(target, new_name)
            how = HOW_SCOPES + (f" ({unavailable})" if unavailable else "")
            if rows:
                left = (
                    '\nNot renamed (receiver unknown, the name is defined more than once in the project; mode="by_name" renames all):\n'
                    + "\n".join(rows)
                )
        if not changes:
            return f"No place of {target.qual} found." + left
        return self._apply_rename(old_name, new_name, changes, how, left)

    def _server_leftovers(self, target: RefTarget, changes: Changes) -> str:
        """Return the places the syntax assigns to the definition that the language server did not rename (a receiver whose type it does not know), one `file:line` each; empty when there are none.

        The server renames what it can type; a call on an untyped receiver stays as it is. Only the lines are named, nothing is changed: the caller decides.
        """
        done: set[tuple[str, int]] = set()
        for rel, (old, new, _count) in changes.items():
            done.update(
                (rel, number)
                for number, (a, b) in enumerate(
                    zip(old.split("\n"), new.split("\n"), strict=False), 1
                )
                if a != b
            )
        try:
            places, _unique, texts = self._target_places(target)
        except (ToolError, ValueError):
            return ""
        seen: set[tuple[str, int]] = set()
        rest: list[Place] = []
        for place in places:
            key = (place.rel, place.line)
            if key not in done and key not in seen:
                seen.add(key)
                rest.append(place)
        if not rest:
            return ""
        rows = refs_to_notes(
            rest,
            {rel: text.split("\n") for rel, text in texts.items()},
            LEFTOVER_ROWS,
        )
        more = (
            f"\n(and {len(rest) - LEFTOVER_ROWS} more)"
            if len(rest) > LEFTOVER_ROWS
            else ""
        )
        return (
            f"\nNot renamed ({len(rest)} places the syntax assigns to {target.qual}; the language server does not know the type of the receiver). "
            'Check each one and change it with edit_file, or use mode="by_name" if every identifier of that name should change:\n'
            + "\n".join(rows)
            + more
        )

    def _attribute_targets(self, name: str) -> list[RefTarget]:
        """Return the target for `Class.attribute` when the class exists in the project and the attribute is only assigned through `self` (it has no definition of its own in the index); else nothing."""
        owner, _dot, attribute = name.rpartition(".")
        if not owner or not attribute.isidentifier():
            return []
        classes, _subs = self.class_map()
        found = classes.get(owner.rsplit(".", 1)[-1], [])
        if len(found) != 1:
            return []
        rel, qual = found[0]
        record = self._symbol(rel, qual)
        if record is None:
            return []
        return [
            RefTarget(
                rel, f"{qual}.{attribute}", "attribute", record["l"], record["e"]
            ),
        ]

    def _rename_clash(self, target: RefTarget, new_name: str) -> str:
        """Return why `new_name` cannot be used (a definition of that name stands in the same scope), or an empty text."""
        for rel, owner in sorted(self._family(target)) or [(target.rel, "")]:
            try:
                text = self.files.read(rel)
                tree = ast.parse(text)
            except (ToolError, SyntaxError):
                continue
            if definition_places(rel, tree, owner, new_name, text.split("\n")):
                where = f"in {owner} " if owner else ""
                return f"{new_name} already exists {where}({rel}): choose another name. Nothing was renamed."
        return ""

    def _scan_order(self, target: RefTarget, name: str) -> list[str]:
        """Return the files that can hold uses of `name`: the file of the definition first, then the files of its folder, then the rest."""
        home = target.rel.rsplit("/", 1)[0] if "/" in target.rel else ""
        return sorted(
            (
                rel
                for rel, record in self.index.files.items()
                if name in record["uses"]
                or rel == target.rel
                or any(s["n"] == name for s in record["symbols"])
            ),
            key=lambda rel: (rel != target.rel, not rel.startswith(home), rel),
        )

    def _within(
        self, files: list[str], first: str, seconds: float | None
    ) -> Iterator[str]:
        """Yield the files while the time lasts (`first` always); the rest is counted in `places_skipped`."""
        stop = None if seconds is None else time.monotonic() + seconds
        self.places_skipped = 0
        for position, rel in enumerate(files):
            if stop is not None and time.monotonic() > stop and rel != first:
                self.places_skipped = len(files) - position
                return
            yield rel

    def _target_places(
        self,
        target: RefTarget,
        seconds: float | None = None,
    ) -> tuple[list[Place], bool, dict[str, str]]:
        """Return every place of a definition (the definitions of its family and the uses the syntax assigns to it), whether its name is defined only once in the project, and the texts that were read (for the lines of the answer).

        With `seconds` the scan of the files stops after that time (the file of the definition and the files next to it first); `places_skipped` then says how many files were not scanned.
        """
        texts: dict[str, str] = {}
        trees: dict[str, ast.Module | None] = {}

        def parse(rel: str) -> ast.Module | None:
            if rel not in trees:
                try:
                    texts[rel] = self.files.read(rel)
                    trees[rel] = ast.parse(texts[rel])
                except (ToolError, SyntaxError, ValueError):
                    trees[rel] = None
            return trees[rel]

        modules: dict[str, str] = {}
        for rel in sorted(self.index.files, key=len, reverse=True):
            for dotted in self.index.targets(rel):
                modules[dotted] = rel
        resolver = Resolver(modules, parse)
        family = self._family(target)
        resolver.family = family
        name = target.name
        defined = sum(
            1 for _rel, sym in self.index.symbols(variables=True) if sym["n"] == name
        )
        files = self._scan_order(target, name)
        places: list[Place] = []
        for rel in self._within(files, target.rel, seconds):
            tree = parse(rel)
            if tree is not None:
                places.extend(scan_places(rel, tree, target, resolver))
        for rel, owner in sorted(family) or [(target.rel, "")]:
            tree = parse(rel)
            if tree is not None:
                places.extend(
                    definition_places(
                        rel,
                        tree,
                        owner,
                        name,
                        texts[rel].split("\n"),
                    ),
                )
        return places, defined == 1, texts

    def _rename_by_scopes(
        self,
        target: RefTarget,
        new_name: str,
    ) -> tuple[Changes, list[str]]:
        """Plan the rename of one definition by the scopes of the syntax (the assignment of `find_references`): the changes per file and the lines of the uses that were left alone (receiver unknown, the name is defined more than once)."""
        places, unique, texts = self._target_places(target)
        change, leave = split_by_sureness(places, unique=unique)
        changes: Changes = {}
        for rel in sorted({p.rel for p in change}):
            new_text, count = apply_places(
                texts[rel],
                [p for p in change if p.rel == rel],
                target.name,
                new_name,
            )
            try:
                ast.parse(new_text)
            except SyntaxError:
                continue
            if count:
                changes[rel] = (texts[rel], new_text, count)
        return changes, refs_to_notes(
            leave,
            {rel: text.split("\n") for rel, text in texts.items()},
        )

    # -- the language server
    def _rename_with_server(
        self,
        target: RefTarget,
        new_name: str,
    ) -> tuple[Changes | None, str]:
        """Let the language server rename the definition (`textDocument/rename`): return the planned changes and the empty text; None when there is no server, it does not answer or its edits do not fit the code (the caller then uses the syntax), with the sentence that says why when the server could not answer."""
        if self.lsp is None:
            return None, ""
        problem = self.lsp.problem(ROLE_TYPES, self.root)
        if problem:
            return None, UNAVAILABLE.format(problem)
        answer = self._ask_server(target, new_name)
        if answer is None:
            return None, ""
        if not answer.ok:
            return None, answer.unavailable
        return self._server_changes(answer.value, target.name, new_name), ""

    def _ask_server(
        self,
        target: RefTarget,
        new_name: str,
    ) -> Answer[WorkspaceEdit] | None:
        """Ask the language server for the edits of the rename at the name in the definition; None when the definition cannot be located in its file."""
        if self.lsp is None:
            return None
        text = self.files.read(target.rel)
        lines = text.split("\n")
        spots = definition_places(
            target.rel,
            ast.parse(text),
            target.owner,
            target.name,
            lines,
        )
        if not spots:
            return None
        row = lines[spots[0].line - 1]
        column = len(row.encode()[: spots[0].col].decode("utf-8", "ignore")) + 1
        try:
            return self.lsp.operations(self.root, ROLE_TYPES).rename(
                target.rel,
                spots[0].line,
                column,
                new_name,
            )
        except LspUnavailableError as error:
            return Answer(WorkspaceEdit(), error.text(), degraded=error.degraded)
        except ValueError:
            return None

    def _server_changes(
        self,
        edit: WorkspaceEdit,
        old: str,
        new: str,
    ) -> Changes | None:
        """Turn the workspace edit of a rename into (old text, new text, number of edits) per file; None when an edit is not exactly the old name replaced by the new one or the edit does more than change text (a text that is not the code it was asked about is never written)."""
        if edit.operations:
            return None
        changes: Changes = {}
        for file_edit in edit.files:
            rel = file_edit.path
            if (
                not file_edit.edits
                or not rel.endswith(".py")
                or rel not in self.index.files
            ):
                return None
            text = self.files.read(rel)
            rows = text.split("\n")
            for item in file_edit.edits:
                start, end = item.range.start, item.range.end
                if (
                    start.line != end.line
                    or not 1 <= start.line <= len(rows)
                    or rows[start.line - 1][start.column - 1 : end.column - 1] != old
                    or item.new_text != new
                ):
                    return None
            changes[rel] = (
                text,
                apply_edits(text, file_edit.edits),
                len(file_edit.edits),
            )
        return changes or None
