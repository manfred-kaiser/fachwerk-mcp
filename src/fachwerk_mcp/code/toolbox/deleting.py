# Copyright 2026 Manfred Kaiser. Released under the MIT license.
# ruff: noqa: FBT001, FBT002
# A boolean parameter of a tool is part of the tool schema, so it stays positional.
"""The tools that take code away or take a change back: `delete_symbol`, `delete_file` and `undo_changes`.

A deletion never leaves the model blind: `delete_symbol` refuses while the definition is still used (unless forced) and both deleting tools name the uses and the
imports that are broken afterwards. Every deletion is an undo group of the history, so `undo_changes` brings it back.
"""

from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING

from fachwerk_mcp.code.insert import comment_block_start, remove_lines
from fachwerk_mcp.code.pyast import (
    find_definition,
    find_variable,
    imported_module,
    node_span,
    parent_unit,
)
from fachwerk_mcp.code.refs import RefTarget
from fachwerk_mcp.code.rename import refs_to_notes, split_by_sureness
from fachwerk_mcp.code.replace import PREVIEW_MARK
from fachwerk_mcp.code.toolbox.constants import (
    IMPORT_CHECK_FILES,
    IMPORT_PROBLEMS_SHOWN,
    STILL_FILES,
)
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    is_test_path,
    parts_of,
    top_level_names,
    use_lines,
)
from fachwerk_mcp.code.toolbox.plans import Change, Plan
from fachwerk_mcp.code.toolbox.previews import diff_text, preview_answer
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from fachwerk_mcp.code.toolbox.base import HistoryEntry

#: most changes `undo_changes` takes back in one call
MAX_UNDO = 10
#: most uses `delete_symbol` lists when it refuses
BLOCKERS_SHOWN = 8


class Deleting(ToolboxSurface):
    """`delete_symbol`, `delete_file` and `undo_changes` of the toolbox."""

    def undo_changes(self, count: int = 1) -> str:
        """Take back the last changes the write tools made (newest first); a file that was changed differently since stays untouched.

        Only changes made since the server started can be taken back. Use it when a change turned out wrong; the answer names the files that were put back.

        Args:
            count: how many changes to take back (1 to 10)

        """
        if not self.history:
            return "There is nothing to undo. Undo only works for changes these tools made since the server started."
        if self.preview:
            return self._undo_preview(count)
        taken: list[str] = []
        for _ in range(max(1, min(count, MAX_UNDO))):
            if not self.history:
                break
            group = self.history[-1]
            changed = self._changed_since(group)
            if changed:
                return (
                    ("Undone: " + ", ".join(taken) + ". " if taken else "")
                    + f"Not undone: {changed} was changed differently since the change. Nothing of this change was touched."
                )
            for rel, before, after in reversed(group):
                if before is None:
                    self.files.delete(rel)
                    self._tell_servers([rel], deleted=True)
                else:
                    self.files.write(rel, before)
                    self._tell_servers([rel], created=after is None)
                self.changes.append(Change(rel, after, before, f"undone: {rel}"))
                if rel.endswith(".py"):
                    self.index.refresh(rel)
                taken.append(rel)
            self.history.pop()
        self.version += 1
        return "Undone: " + ", ".join(dict.fromkeys(taken)) + "."

    def _undo_preview(self, count: int) -> str:
        """Return what `undo_changes` would take back, newest change first, and write nothing."""
        rows: list[str] = []
        for group in reversed(self.history[-max(1, min(count, MAX_UNDO)) :]):
            changed = self._changed_since(group)
            if changed:
                rows.append(
                    f"Not undone: {changed} was changed differently since the change; this change and the older ones stay."
                )
                break
            for rel, before, after in reversed(group):
                if before is None:
                    rows.append(f"{rel} would be deleted.")
                else:
                    rows.append(
                        f"{rel} would be put back.\n{diff_text(rel, after or '', before)}"
                    )
        return preview_answer(*rows)

    def _changed_since(self, group: list[HistoryEntry]) -> str:
        """Return the first file of an undo group that is not in the state the change left it in, or an empty string."""
        for rel, _before, after in group:
            current = self.files.read(rel) if self.files.exists(rel) else None
            if current != after:
                return rel
        return ""

    def _still_used(self, rel: str, name: str) -> str:
        """Return where a name is still used, read after the change (line numbers as the files are now), or an empty text: by syntax (names, attributes, imports; not local variables of the same name), the changed file first, then code, then tests; at most `STILL_FILES` files, the text counts all places."""
        candidates = sorted(
            (r for r, rec in self.index.files.items() if name in rec["uses"]),
            key=lambda r: (r != rel, is_test_path(r), "/migrations/" in "/" + r, r),
        )
        rows: list[str] = []
        total = files = 0
        for other in candidates:
            try:
                tree = ast.parse(self.files.read(other))
            except (ToolError, SyntaxError, ValueError):
                continue
            lines = use_lines(tree, name)
            if not lines:
                continue
            total += len(lines)
            files += 1
            if len(rows) < STILL_FILES:
                rows.append(f"{other}:" + ", ".join(map(str, lines)))
        if not total:
            return ""
        more = (
            f"; plus {files - len(rows)} more files (all with code_read {name} and view=refs)"
            if files > len(rows)
            else ""
        )
        return (
            f"Check: the name {name} also occurs in {total} places in {files} files, which the index cannot tie to the deleted definition (found by name, lines as they are after the change): "
            + "; ".join(rows)
            + more
            + ". Look at them only if they could mean this definition."
        )

    def _broken_imports(self, files: list[str], modules: set[str]) -> str:
        """Return the imports in `files` that name a module of `modules` that is gone, or a name that such a module no longer defines (a name check from the files as they are now, no type check), with a count; empty when all fit. At most `IMPORT_CHECK_FILES` files are read."""
        checked = [f for f in dict.fromkeys(files) if self.files.exists(f)][
            :IMPORT_CHECK_FILES
        ]
        defined: dict[str, set[str] | None] = {}

        def names_of(target: str) -> set[str] | None:
            if target not in defined:
                defined[target] = top_level_names(self.files.read(target))
            return defined[target]

        rows: list[str] = []
        for other in checked:
            try:
                tree = ast.parse(self.files.read(other))
            except (ToolError, SyntaxError, ValueError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    rows.extend(
                        f"{other}:{node.lineno}: module {alias.name} no longer exists"
                        for alias in node.names
                        if alias.name in modules
                        and not self.index.find_module(alias.name)
                    )
                elif isinstance(node, ast.ImportFrom):
                    rows.extend(
                        self._broken_from_import(other, node, modules, names_of)
                    )
        skipped = len(dict.fromkeys(files)) - len(checked)
        if not rows:
            return (
                f"\nImports checked in {len(checked)} files: all fit"
                + (f" ({skipped} more not checked)." if skipped > 0 else ".")
                if checked
                else ""
            )
        shown = rows[:IMPORT_PROBLEMS_SHOWN]
        return (
            f"\nImports checked in {len(checked)} files: {len(rows)} broken (by name, not type checked):\n"
            + "\n".join(f"  {row}" for row in shown)
            + (
                f"\n  (+{len(rows) - len(shown)} more)"
                if len(rows) > len(shown)
                else ""
            )
            + (f"\n  {skipped} more files not checked." if skipped > 0 else "")
        )

    def _broken_from_import(
        self,
        rel: str,
        node: ast.ImportFrom,
        modules: set[str],
        names_of: Callable[[str], set[str] | None],
    ) -> list[str]:
        """Return the rows for the names of one `from … import` that point at a module that is gone or at a name it no longer defines."""
        module = imported_module(node, rel)
        target = self.index.find_module(module) if module else ""
        rows: list[str] = []
        for alias in node.names:
            full = f"{module}.{alias.name}"
            if module in modules and not target:
                rows.append(f"{rel}:{node.lineno}: module {module} no longer exists")
                break
            if alias.name == "*" or self.index.find_module(full):
                continue
            known = names_of(target) if target else None
            if full in modules and not (known and alias.name in known):
                rows.append(f"{rel}:{node.lineno}: module {full} no longer exists")
            elif module in modules and known is not None and alias.name not in known:
                rows.append(
                    f"{rel}:{node.lineno}: {alias.name} no longer exists in {module}",
                )
        return rows

    def _delete_blockers(
        self,
        rel: str,
        wanted: str,
        start: int,
        end: int,
        ignore: Collection[str] = (),
    ) -> tuple[list[str], int]:
        """Return the lines `file:line  source` and the number of the uses that would break when the definition `wanted` (lines `start`..`end` of `rel`) is deleted: the uses the syntax assigns to it, outside its own lines."""
        try:
            found, sym = self.locate(f"{rel}:{wanted}")
        except ToolError:
            return [], 0
        target = RefTarget(found, sym["q"], sym["k"], sym["l"], sym["e"])
        places, unique, texts = self._target_places(target)
        uses, _left = split_by_sureness(
            [p for p in places if p.how != "Definition"],
            unique=unique,
        )
        uses = [
            p
            for p in uses
            if p.rel not in ignore and not (p.rel == rel and start <= p.line <= end)
        ]
        rows = refs_to_notes(
            uses,
            {name: text.split("\n") for name, text in texts.items()},
            limit=BLOCKERS_SHOWN,
        )
        return rows, len(uses)

    def _plan_delete_symbol(
        self,
        rel: str,
        before: str,
        symbol: str,
        *,
        force: bool = False,
        ignore: Collection[str] = (),
    ) -> Plan | str:
        """Plan the deletion of a definition (with its decorators and the comments above it) from the text `before` of `rel`; a text instead of a plan is a refusal.

        Uses the syntax assigns to the definition refuse the deletion unless `force`; uses in the files `ignore` (those a batch has already changed) do not count.
        """
        wanted = ".".join(parts_of(symbol))
        tree = ast.parse(before)
        definition = find_definition(tree, parts_of(wanted))
        node = definition or find_variable(tree, parts_of(wanted))
        if node is None:
            return f"{wanted} not found in {rel}. code_read {rel} shows the names. Nothing was written."
        start, end = node_span(node)
        if not force:
            rows, total = self._delete_blockers(rel, wanted, start, end, ignore)
            if total:
                more = f"\n(and {total - len(rows)} more)" if total > len(rows) else ""
                return (
                    f"{wanted} is still used in {total} places; nothing was deleted. Change the uses first or set force=true:\n"
                    + "\n".join(rows)
                    + more
                )
        lines = before.splitlines()
        first = comment_block_start(lines, start - 1, node.col_offset) + 1
        kept = remove_lines(lines, first, end, node.col_offset)
        after = "\n".join(kept) + ("\n" if before.endswith("\n") else "")
        # a variable is no unit of the check: deleting it changes the module or the class around it
        expect = (
            ("subtree", re.sub(r"#1$", "", wanted))
            if definition
            else ("container", parent_unit(wanted))
        )
        return Plan(after, expect)

    def delete_symbol(self, path: str, symbol: str, force: bool = False) -> str:
        """Delete a whole definition (function, class, method, module variable) with its decorators; while it is still used nothing happens, unless force=true.

        Returns the check of the file, the places that still use the name and the imports that are broken afterwards.

        Args:
            path: the Python file, relative to the project
            symbol: name or Class.method
            force: delete even when there are uses (they are named afterwards)

        """
        rel = self._python_file(path, "delete_symbol")
        before = self.files.read(rel)
        wanted = ".".join(parts_of(symbol))
        plan = self._plan_delete_symbol(rel, before, wanted, force=force)
        if isinstance(plan, str):
            return plan
        text = self.write(rel, before, plan.after, None, {})
        if self.preview:
            return text
        still = self._still_used(rel, wanted.rsplit(".", 1)[-1].split("#")[0])
        if still:
            text += "\n" + still
        if "." not in wanted:
            text += self._broken_imports(
                self.index.importers(rel),
                self.index.targets(rel),
            )
        return text

    def delete_file(self, path: str) -> str:
        """Delete a Python file (.py, .pyi) of the project (undo_changes brings it back) and name the files that import it; a deletion that breaks the types of a file that uses it is refused.

        Folders are not deleted. Files that look like credentials are never touched.

        Args:
            path: the Python file, relative to the project

        """
        rel = self.files.rel(path)
        if self.files.is_dir(rel):
            return f"{rel} is a folder; folders are not deleted. Nothing was changed. Delete the files in it one by one with delete_file."
        if self.files.is_secret(rel):
            msg = f"{rel} looks like a secret and is not touched. Continue without this file; the user changes it themselves."
            raise ToolError(msg)
        self._require_python(rel, "delete_file")
        if not self.files.exists(rel):
            return f"{rel} does not exist. Nothing was changed. code_read of a folder shows the existing paths."
        before = self.files.read(rel)
        indexed = rel in self.index.files
        importers = self.index.importers(rel) if indexed else []
        modules = self.index.targets(rel) if indexed else set()
        shown = importers[:STILL_FILES]
        warning = (
            f"\nWarning: imported by {len(importers)} files: "
            + ", ".join(shown)
            + (
                f" (+{len(importers) - len(shown)} more)"
                if len(importers) > len(shown)
                else ""
            )
            + ". Check or adapt."
            if importers
            else ""
        )
        if self.preview:
            return f"{PREVIEW_MARK}\n{rel} would be deleted.{warning}"
        self.files.delete(rel)
        self._tell_servers([rel], deleted=True)
        self.version += 1
        self._push_history([(rel, before, None)])
        self.changes.append(Change(rel, before, None, f"deleted: {rel}"))
        if rel.endswith(".py"):
            self.index.refresh(rel)
        if not importers:
            return f"{rel} deleted."
        return f"{rel} deleted.{warning}" + self._broken_imports(importers, modules)
