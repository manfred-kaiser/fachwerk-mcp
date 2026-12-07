# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`move_file`: move or rename a Python file, or move one function or class into another module, and point the imports of the other files at the new place.

Both forms are all or nothing: every file that changes goes through the write gate first, and one refusal means nothing is written. The imports are rewritten by
syntax (`fachwerk_mcp.code.import_edits`, `fachwerk_mcp.code.move`); what still names the old module and could not be rewritten is reported.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.code.import_edits import (
    module_parts,
    rewrite_importer,
    rewrite_moved,
)
from fachwerk_mcp.code.move import plan_move, retarget_importer
from fachwerk_mcp.code.toolbox.constants import MAX_BATCH_FILES
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    clip,
    module_name,
    rewrite_imports,
)
from fachwerk_mcp.code.toolbox.plans import Change
from fachwerk_mcp.code.toolbox.previews import preview_answer
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

if TYPE_CHECKING:
    from fachwerk_mcp.code.gate_verdict import Verdict

NOT_TOUCHED = "Files that look like secrets are not touched. Continue without this file; the user changes it themselves."
#: most characters of the refusals of the gate in an answer
BLOCKED_LIMIT = 1500
REPORTS_LIMIT = 2000
#: most files named as still to check
LEFT_SHOWN = 6


class Moving(ToolboxSurface):
    """`move_file` of the toolbox."""

    def _module_pairs(
        self,
        old: str,
        new: str,
        old_name: str,
        new_name: str,
    ) -> list[tuple[str, str]]:
        """Return (old module name, new module name) for every name under which other files import the module: in a monorepo `libs/util/util/text.py` is imported as `util.text`, not by its path."""
        pairs = [(old_name, new_name)]
        old_full = self.index.dotted().get(old, "")
        new_full = ".".join(new.removesuffix(".py").split("/"))
        for target in sorted(self.index.targets(old) - {old_name}, key=len):
            prefix = (
                old_full[: len(old_full) - len(target)]
                if old_full.endswith(target)
                else None
            )
            if prefix is not None and new_full.startswith(prefix):
                pairs.append((target, new_full[len(prefix) :]))
        return pairs

    def _move_symbol(self, path: str, new_path: str, symbol: str) -> str:
        """Move one function or class of a module into another module (all or nothing): the moved code gets the imports it needs, the other files that import it are pointed at the new module."""
        old = self._python_file(path, "move_file")
        new = self._python_file(new_path, "move_file")
        if old == new:
            return "Source and target are the same file. Nothing was changed. Give a different target."
        if self.files.is_secret(old) or self.files.is_secret(new):
            raise ToolError(NOT_TOUCHED)
        if not self.files.exists(old) or self.files.is_dir(old):
            return f"{old} does not exist or is a folder. Nothing was changed. outline of a folder shows the paths."
        old_text = self.files.read(old)
        new_text = self.files.read(new) if self.files.exists(new) else ""
        old_name, new_name = module_name(old), module_name(new)
        symbol = symbol.strip()
        plan = plan_move(
            old_text,
            new_text,
            symbol,
            module_parts(old),
            module_parts(new),
            old_name,
            new_name,
        )
        if isinstance(plan, str):
            return plan
        original = {old: old_text, new: new_text}
        texts = {old: plan.old_text, new: plan.new_text}
        pairs = self._module_pairs(old, new, old_name, new_name)
        importers = self.index.importers(old) if old in self.index.files else []
        for other in importers:
            if other in (old, new):
                continue
            source = self.files.read(other)
            updated = retarget_importer(
                source,
                other.split("/")[:-1],
                symbol,
                module_parts(old),
                module_parts(new),
                pairs,
            )
            if updated != source:
                original[other], texts[other] = source, updated
        files = list(texts)
        if len(files) > MAX_BATCH_FILES:
            msg = f"The move touches {len(files)} files, at most {MAX_BATCH_FILES} per call. Nothing was changed."
            raise ToolError(msg)
        verdicts = self._batch_verdicts(files, original, texts)
        blocked = [f"- {rel}: {v.blocked}" for rel, v in verdicts.items() if v.blocked]
        if blocked:
            msg = "Nothing was moved (all or nothing), the check refuses:\n" + clip(
                "\n".join(blocked),
                BLOCKED_LIMIT,
            )
            raise ToolError(msg)
        others = [
            rel
            for rel, record in self.index.files.items()
            if rel not in texts and symbol in record["uses"]
        ]
        notes = [
            f"Still to check (they name {symbol}, perhaps through the module {old_name}): {', '.join(others[:LEFT_SHOWN])}."
        ] * bool(others)
        changed_elsewhere = ", ".join(f for f in files if f not in (old, new))
        return self._batch_commit(
            files,
            original,
            verdicts,
            f"{symbol} moved from {old} to {new}; imports adjusted in: {changed_elsewhere or 'no other file'}.",
            notes,
        )

    def _move_refusal(self, old: str, new: str) -> str:
        """Return why a file cannot be moved (a text for the model), an empty string when it can; `ToolError` for files that look like secrets."""
        if not (old.endswith(".py") and new.endswith(".py")):
            return "Only Python files (.py) can be moved. Nothing was changed. Create other files anew with write_file and delete the old ones with delete_file."
        if not self.files.exists(old) or self.files.is_dir(old):
            return f"{old} does not exist or is a folder. Nothing was changed. outline of a folder shows the paths."
        if old.endswith("__init__.py") or new.endswith("__init__.py"):
            return "The __init__.py of a package is not moved (the imports of the package cannot be adjusted safely). Nothing was changed. Adjust the imports by hand with edit_file."
        if self.files.exists(new):
            return f"{new} already exists. Nothing was changed. Choose another target name."
        if self.files.is_secret(old) or self.files.is_secret(new):
            raise ToolError(NOT_TOUCHED)
        return ""

    def move_file(self, path: str, new_path: str, symbol: str = "") -> str:
        """Move or rename a Python file and fix the imports of the other files (relative ones too) and the relative imports of the file itself; anything else that names the old name is reported.

        With `symbol` only that function or class moves into the file `new_path`, with the imports it needs. All or nothing; undo_changes takes it back.

        Args:
            path: the Python file to move, relative to the project
            new_path: the new place (a new file, or with symbol an existing module)
            symbol: move only this function or class (module level) into the file new_path, with its imports

        """
        if symbol.strip():
            return self._move_symbol(path, new_path, symbol)
        old = self.files.rel(path)
        new = self.files.rel(new_path)
        refusal = self._move_refusal(old, new)
        if refusal:
            return refusal
        text = self.files.read(old)
        old_mod, new_mod = module_parts(old), module_parts(new)
        moved = rewrite_moved(text, old_mod, new_mod)
        old_name, new_name = module_name(old), module_name(new)
        importers = self.index.importers(old) if old in self.index.files else []
        modules = self.index.targets(old) if old in self.index.files else set()
        pairs = self._module_pairs(old, new, old_name, new_name)
        rewritten: dict[str, tuple[str, str]] = {}
        for other in importers:
            source = self.files.read(other)
            updated = source
            for from_name, to_name in pairs:
                updated = rewrite_imports(updated, from_name, to_name)
            updated = rewrite_importer(
                updated,
                other.split("/")[:-1],
                old_mod,
                new_mod,
            )
            if updated != source:
                rewritten[other] = (source, updated)
        verdicts, blocked = self._check_moved(new, moved, rewritten)
        if blocked:
            return "Nothing was moved (all or nothing), the check refuses:\n" + clip(
                "\n".join(blocked),
                BLOCKED_LIMIT,
            )
        if self.preview:
            # the new module was on disk while the importers were checked: take it away again
            self.files.delete(new)
            self._tell_servers([new], deleted=True)
            return preview_answer(
                f"{old} would be moved to {new}; imports would be adjusted in: {', '.join(rewritten) or 'no file'}.",
                "(The new module existed for a moment so that the files that import it could be checked; it is removed again.)",
            )
        mark = self._history_mark()
        self.files.delete(old)
        self._tell_servers([old], deleted=True)
        self._push_history([(old, text, None), (new, None, moved)])
        self.changes.append(Change(old, text, None, f"moved to {new}"))
        self.changes.append(Change(new, None, moved, f"moved from {old}"))
        reports = [
            self._commit(rel, before, verdicts[rel], None, follow=False)
            for rel, (before, _after) in rewritten.items()
        ]
        self._merge_history(mark)
        self.version += 1
        for rel in (old, new):
            self.index.refresh(rel)
        left = [
            rel
            for rel, record in self.index.files.items()
            if rel != new
            and old_name.rsplit(".", 1)[-1] in record["uses"]
            and old_name in self.files.read(rel)
        ]
        return (
            f"{old} moved to {new}; imports adjusted in: {', '.join(rewritten) or 'no file'}."
            + (
                f"\nStill to check (names {old_name}): {', '.join(left[:LEFT_SHOWN])}."
                if left
                else ""
            )
            + ("\n" + clip("\n".join(reports), REPORTS_LIMIT) if reports else "")
            + self._broken_imports([*importers, *left], modules)
        )

    def _check_moved(
        self,
        new: str,
        moved: str,
        rewritten: dict[str, tuple[str, str]],
    ) -> tuple[dict[str, Verdict], list[str]]:
        """Check the rewritten importers with the new module on disk; return their verdicts and the refusals (empty when all pass). A refusal, or an error on the way, removes the new module again."""
        # the new module is on disk while the importers are checked: the type server resolves imports from disk only (an open document is not importable)
        self.files.write(new, moved)
        self._tell_servers([new], created=True)
        blocked = ["(check aborted)"]
        verdicts: dict[str, Verdict] = {}
        try:
            with self.gate.bundle(rewritten) as overlay:
                verdicts = {
                    rel: self.gate.check(rel, before, after, overlay=overlay)
                    for rel, (before, after) in rewritten.items()
                }
            blocked = [
                f"{rel}: {v.blocked}" for rel, v in verdicts.items() if v.blocked
            ]
        finally:
            if blocked:
                self.files.delete(new)
                self._tell_servers([new], deleted=True)
        return verdicts, blocked
