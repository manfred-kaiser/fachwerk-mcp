# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The machinery of changes over several files (`apply_changes`, `replace_in_files`, `apply_patch`, rename, move) and the sync with the disk.

A batch works on the texts in memory: `_batch_load` and `_batch_step` build the planned texts, `_batch_verdicts` checks every file once with the language servers
looking at the planned texts of all files (`CodeGate.bundle`), `_batch_commit` writes the checked files one by one and puts the earlier ones back when one cannot be
written. The language servers are told about written, created and deleted files through the hub (`LspHub.announce`; the client sends
`workspace/didChangeWatchedFiles`, which `ty` needs before every check).
"""

from __future__ import annotations

import ast
import contextlib
from typing import TYPE_CHECKING

from fachwerk_mcp.code import timing
from fachwerk_mcp.code.pyast import (
    find_definition,
    head_dump,
    meant_text,
    new_definition_hint,
    structure_diff,
    unexpected_changes,
)
from fachwerk_mcp.code.regex_edit import wants_multiple
from fachwerk_mcp.code.toolbox.constants import BATCH_REPORT, NOTHING_WRITTEN
from fachwerk_mcp.code.toolbox.helpers import ToolError, clip
from fachwerk_mcp.code.toolbox.plans import Plan
from fachwerk_mcp.code.toolbox.previews import file_preview, preview_answer
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface
from fachwerk_mcp.lsp.freshness import (
    FILE_CHANGED,
    FILE_CREATED,
    FILE_DELETED,
    WATCHED_SUFFIXES,
)

if TYPE_CHECKING:
    from collections.abc import Collection

    from fachwerk_mcp.code.gate_verdict import Verdict
    from fachwerk_mcp.code.index import SyncResult

#: the tools of a batch that work on Python definitions and so need a Python file
SYMBOL_TOOLS = frozenset(
    {"replace_symbol", "replace_in_symbol", "add_code", "delete_symbol"},
)


class Batch(ToolboxSurface):
    """The batch machinery and `sync_with_disk` (a mixin of `Toolbox`)."""

    def _batch_target(self, number: int, item: dict[str, str]) -> str:
        """Return the checked relative path of one change of a batch (`ToolError` names the change)."""
        try:
            if item["tool"] in SYMBOL_TOOLS:
                rel = self._python_file(item["path"], item["tool"])
            else:
                rel = self.files.rel(item["path"])
            if item["tool"] in {"edit_file", "write_file"}:
                self._refuse_secret(
                    rel,
                    "changed" if item["tool"] == "edit_file" else "written",
                )
                self._require_python(rel, item["tool"])
        except ToolError as error:
            reason = NOTHING_WRITTEN.sub("", str(error)).strip().rstrip(".")
            msg = f"Change {number} ({item['tool']} {item['path']}) refused: {reason}. Nothing was written, all files are unchanged."
            raise ToolError(msg) from None
        return rel

    def _batch_load(self, rel: str, tool: str) -> str:
        """Return the text a batch starts from for a file: its content, or an empty text for a file that a change may create."""
        if tool in {"add_code", "write_file"} and not self.files.exists(rel):
            return ""
        return self.files.read(rel)

    def _batch_plan(
        self,
        rel: str,
        before: str,
        item: dict[str, str],
        *,
        fresh: bool,
        changed: Collection[str] = (),
    ) -> Plan | str:
        """Plan one change of a batch on the text `before` with the planner of its tool; a text instead of a plan is a refusal."""
        tool = item["tool"]
        if tool == "replace_symbol":
            return self._plan_replace_symbol(
                rel,
                before,
                item["symbol"],
                item["new_source"],
            )
        if tool == "replace_in_symbol":
            return self._plan_replace_in_symbol(
                rel,
                before,
                item["symbol"],
                item["old_string"],
                item["new_string"],
                item.get("mode", "literal"),
                wants_multiple(item.get("allow_multiple", "")),
            )
        if tool == "add_code":
            return self._plan_add_code(
                rel,
                before,
                item["new_source"],
                item.get("symbol", ""),
                item.get("where", "after"),
            )
        if tool == "delete_symbol":
            # the uses in the files this call has already changed do not hold the deletion back: it is the same call that removes them
            return self._plan_delete_symbol(
                rel,
                before,
                item["symbol"],
                ignore=changed,
            )
        if tool == "edit_file":
            return self._plan_edit_file(
                rel,
                before,
                item["path"],
                item["old_string"],
                item["new_string"],
                item.get("mode", "literal"),
                wants_multiple(item.get("allow_multiple", "")),
            )
        if not fresh:
            msg = f"{rel} was already changed in this call: continue with add_code or edit_file."
            raise ToolError(msg)
        self._check_overwrite(rel, before)
        return Plan(item["content"])

    def _changed_files(self, texts: dict[str, str]) -> list[str]:
        """Return the files of a batch whose text in memory differs from the text on disk (the changes made so far, a new file counts)."""
        changed = []
        for rel, text in texts.items():
            try:
                same = self.files.read(rel) == text
            except ToolError:
                same = False
            if not same:
                changed.append(rel)
        return changed

    def _batch_step(
        self,
        rel: str,
        texts: dict[str, str],
        wanted: dict[str, str],
        item: dict[str, str],
        *,
        fresh: bool,
    ) -> str:
        """Apply one change to the text of its file in memory and check it against the state before it (syntax, nothing outside of the target); return the note for the answer."""
        before = texts[rel]
        plan = self._batch_plan(
            rel,
            before,
            item,
            fresh=fresh,
            changed=self._changed_files(texts),
        )
        if isinstance(plan, str):
            raise ToolError(plan)
        if rel.endswith(".py"):
            try:
                ast.parse(plan.after)
            except SyntaxError as error:
                msg = f"The result would not be valid Python ({error.msg}, line {error.lineno}). Correct the code and try again."
                raise ToolError(msg) from None
            if before and plan.expect is not None:
                bad = unexpected_changes(
                    plan.expect,
                    structure_diff(before, plan.after),
                )
                if bad:
                    msg = (
                        f"The change would also alter code outside of what was meant: {', '.join(bad[:8])}.{meant_text(plan.expect)} "
                        "That usually means wrong indentation or an inserted block that does not fit."
                        + new_definition_hint(bad)
                    )
                    raise ToolError(msg)
            problem = self._heads_problem(plan.after, plan.intended)
            if problem:
                raise ToolError(problem)
        texts[rel] = plan.after
        wanted.update(plan.intended)
        return plan.note

    @staticmethod
    def _heads_problem(text: str, intended: dict[str, str]) -> str:
        """Return what is wrong when a definition the tools meant to put in is not in the text with its signature, else an empty string."""
        if not intended:
            return ""
        tree = ast.parse(text)
        for qual, head in intended.items():
            node = find_definition(tree, qual.split("."))
            if node is None:
                return f"Afterwards {qual} is not at the expected place in the file. Check the code and the indentation."
            if head_dump(node) != head:
                return f"Afterwards {qual} does not have the intended signature (name, decorators, arguments, return type)."
        return ""

    def _batch_verdicts(
        self,
        files: list[str],
        original: dict[str, str],
        texts: dict[str, str],
        intended: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, Verdict]:
        """Check every file of a batch; the type check sees all files in their new state (`CodeGate.bundle`), the other checks need one file each."""
        verdicts: dict[str, Verdict] = {}
        with self.gate.bundle(
            {rel: (original[rel], texts[rel]) for rel in files}
        ) as overlay:
            for rel in files:
                current = {
                    qual: head
                    for qual, head in (intended or {}).get(rel, {}).items()
                    if not self._heads_problem(texts[rel], {qual: head})
                }
                verdicts[rel] = self.gate.check(
                    rel,
                    original[rel],
                    texts[rel],
                    None,
                    current,
                    overlay,
                )
        return verdicts

    def _batch_commit(
        self,
        files: list[str],
        original: dict[str, str],
        verdicts: dict[str, Verdict],
        head: str,
        notes: list[str],
    ) -> str:
        """Write the checked files one by one (a file that cannot be written puts the earlier ones back) and build the answer: one report per file, then the facts for all.

        Before the first write the files outside the batch that use what it changes are type checked; one that it breaks stops the batch (`ToolError`, nothing written). In a preview nothing is written: the answer shows each file as a diff.
        """
        if self.preview:
            return clip(
                preview_answer(
                    f"{len(files)} files would be changed (checked once per file at the end):",
                    *notes,
                    *(file_preview(rel, original[rel], verdicts[rel]) for rel in files),
                ),
                BATCH_REPORT,
            )
        mark = len(self.changes)
        history_mark = self._history_mark()
        reports: list[str] = []
        try:
            reports.extend(
                self._commit(rel, original[rel], verdicts[rel], None, follow=False)
                for rel in files
            )
        except ToolError as error:
            for change in reversed(self.changes[mark:]):
                if change.before is None:
                    self.files.delete(change.rel)
                else:
                    with contextlib.suppress(ToolError):
                        self.files.write(change.rel, change.before)
                if change.rel.endswith(".py"):
                    self.index.refresh(change.rel)
            del self.changes[mark:]
            self._drop_history(history_mark)
            msg = f"Writing failed: {error} Files already written were put back. Repeat the call; if that does not help, tell the user the error."
            raise ToolError(msg) from None
        self._merge_history(history_mark)
        units = [
            unit
            for rel in files
            if rel.endswith(".py") and original[rel]
            for unit in self.changed_units(rel, original[rel], verdicts[rel].text)
        ]
        with timing.step("follow-up"):
            tail = self.follow_up(units)
        clock = timing.current_line()
        body = "\n".join([head, *notes, *reports, *([clock] if clock else [])])
        return clip(body, BATCH_REPORT) + (f"\n{tail}" if tail else "")

    def _tell_servers(
        self,
        rels: list[str],
        *,
        created: bool = False,
        deleted: bool = False,
    ) -> None:
        """Tell the language servers of the project that files were written, created or deleted (a created or deleted module changes how imports resolve)."""
        if self.lsp is None:
            return
        kind = FILE_DELETED if deleted else FILE_CREATED if created else FILE_CHANGED
        changes = [(rel, kind) for rel in rels if rel.endswith(WATCHED_SUFFIXES)]
        if changes:
            with timing.step("lsp notify"):
                self.lsp.announce(self.root, changes)

    def sync_with_disk(self) -> SyncResult:
        """Pick up changes made outside of the tools (an editor, `git checkout`, another tool): the index parses the files that differ and the running language servers are told.

        Called before every call of an external client, so that every tool sees the state on the disk. `version` stays as it is (it counts writes of the tools).
        """
        with timing.step("disk sync"):
            result = self.index.sync()
        if result:
            self._tell_servers(result.created, created=True)
            self._tell_servers(result.changed)
            self._tell_servers(result.deleted, deleted=True)
        return result
