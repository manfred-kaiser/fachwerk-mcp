# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The write tools as the client sees them: one vocabulary (`target`, `old`, `new`, ...) over the methods of the toolbox.

Each method resolves its `target` with `Toolbox.resolve_target` (a write refuses a target that names several definitions), calls the method of the toolbox that does the work, and starts the answer with a line that says what the target was. The planners and the gate are those of the toolbox.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Final

from fachwerk_mcp.code import selector
from fachwerk_mcp.code.replace import PREVIEW_MARK
from fachwerk_mcp.code.toolbox import ToolError, targets
from fachwerk_mcp.toolsets.code.surface_read import READ_SURFACE_TOOLS, ReadSurface

if TYPE_CHECKING:
    from collections.abc import Callable

    from fachwerk_mcp.code.toolbox import Toolbox
    from fachwerk_mcp.code.toolbox.targets import Resolved

#: the fields of a change of `apply_changes` that were renamed, by tool (new field to old field)
BATCH_FIELDS: Final[dict[str, dict[str, str]]] = {
    "replace_symbol": {"new": "new_source"},
    "replace_in_symbol": {
        "old": "old_string",
        "new": "new_string",
        "all_matches": "allow_multiple",
    },
    "add_code": {"new": "new_source"},
    "edit_file": {
        "old": "old_string",
        "new": "new_string",
        "all_matches": "allow_multiple",
    },
    "write_file": {"new": "content"},
    "delete_symbol": {},
}
#: the tools of a batch that name a definition (the others name a file)
BATCH_SYMBOL_TOOLS: Final = frozenset(
    {"replace_symbol", "replace_in_symbol", "delete_symbol"}
)
PYTHON_PATH: Final = re.compile(r"\.pyi?$")


class WriteSurface:  # pylint: disable=too-many-public-methods
    """The write tools: every public method is a tool of the same name."""

    def __init__(self, box: Toolbox) -> None:
        """Take the toolbox of the project that does the work."""
        self._box = box

    # --- the tools ---

    def replace_symbol(
        self,
        target: str,
        new: str,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Replace a whole definition (function, method, class) or a module or class level variable. You pass only the code; the system indents it (it does not format) and checks it.

        Args:
            target: the definition: `path.py:Class.method` (`#2` for the second of a name that the file defines twice), or its name when that is unique in the project
            new: the complete new definition (decorators included); no placeholder comments; new definitions beside it (same class or module, not in the file yet) are part of the call
            dry_run: only check and show what the call would change, write nothing

        """
        found = self._definition(target)
        rel, symbol = self._file_and_symbol(found)
        return self._run(
            found,
            lambda: self._box.replace_symbol(rel, symbol, new),
            dry_run=dry_run,
        )

    def replace_in_symbol(
        self,
        target: str,
        old: str,
        new: str,
        regex: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
        all_matches: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        r"""Replace a piece of text (exactly once) inside one definition or variable. Nothing outside the definition can change.

        Use it for a small change in a long definition; `old` must occur exactly once in it (more context makes it unique), or set `all_matches` to replace every occurrence, or use `regex`. Layout differences (spaces, line breaks, commas) are tolerated when the text is otherwise unique; the answer says so.

        Args:
            target: the definition: `path.py:Class.method`, or its name when that is unique in the project
            old: the text to replace (a pattern with `regex`)
            new: the new text (`\1` may stand for a group with `regex`)
            regex: `old` is a regular expression and `new` may contain \1
            all_matches: replace every place the text occurs (or every match with regex), not only a single one
            dry_run: only check and show what the call would change, write nothing

        """
        found = self._definition(target)
        rel, symbol = self._file_and_symbol(found)
        mode = "regex" if regex else "literal"
        return self._run(
            found,
            lambda: self._box.replace_in_symbol(
                rel, symbol, old, new, mode, all_matches
            ),
            dry_run=dry_run,
        )

    def add_code(
        self,
        target: str,
        new: str,
        where: str = "after",
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Insert new code. With a definition as `target`: `before` or `after` put it next to the definition, `start` at the beginning of its body (a field), `end` at the end of its body (a method). With a file as `target`: `start` is the import block, otherwise the end of the file.

        Use it for a new function, method, field or import. A definition that already exists is refused: change it with replace_symbol. The system indents the code (it does not format) and checks it.

        Args:
            target: the definition the place refers to (`path.py:Class.method`), or the Python file as a whole (a file that does not exist is created)
            new: the code to insert
            where: before, after, start or end
            dry_run: only check and show what the call would change, write nothing

        """
        try:
            found = self._box.resolve_target(target, write=True)
        except ToolError as error:
            path = self._new_python_file(target, error)
            return self._run(
                f"Target: {path} (new file)",
                lambda: self._box.add_code(path, new, "", where),
                dry_run=dry_run,
            )
        if found.kind == targets.SYMBOL:
            rel, symbol = self._file_and_symbol(found)
        elif found.kind == targets.FILE:
            rel, symbol = found.rel, ""
        else:
            raise self._needs(target, "add_code", "a definition or a Python file")
        return self._run(
            found,
            lambda: self._box.add_code(rel, new, symbol, where),
            dry_run=dry_run,
        )

    def edit_file(
        self,
        target: str,
        old: str,
        new: str,
        regex: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
        all_matches: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        r"""Change Python files only with the write tools, not an editor or shell: only they check. Replace a piece of text (exactly once, or every occurrence with all_matches) in a Python file (.py, .pyi).

        Args:
            target: the Python file, relative to the project
            old: the text to replace, or a pattern with regex
            new: the new text (with regex it may contain \1)
            regex: `old` is a regular expression and `new` may contain \1
            all_matches: replace every place the text occurs (or every match with regex), not only a single one
            dry_run: only check and show what the call would change, write nothing

        """
        found = self._file(target, "edit_file")
        mode = "regex" if regex else "literal"
        return self._run(
            found,
            lambda: self._box.edit_file(found.rel, old, new, mode, all_matches),
            dry_run=dry_run,
        )

    def write_file(
        self,
        target: str,
        new: str,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Create a new Python file (.py, .pyi). Change existing Python code with replace_symbol, replace_in_symbol, edit_file or add_code.

        Args:
            target: the new Python file, relative to the project
            new: the whole text of the file
            dry_run: only check and show what the call would change, write nothing

        """
        parsed = selector.parse(target)
        if parsed.kind not in {selector.BARE, selector.PATH}:
            raise self._needs(target, "write_file", "a file path")
        path = parsed.path or parsed.text
        return self._run(
            f"Target: {path} (new file)",
            lambda: self._box.write_file(path, new),
            dry_run=dry_run,
        )

    def delete_symbol(
        self,
        target: str,
        force: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Delete a whole definition (function, class, method, module variable) with its decorators; while it is still used nothing happens, unless force=true.

        Returns the check of the file, the places that still use the name and the imports that are broken afterwards.

        Args:
            target: the definition: `path.py:Class.method`, or its name when that is unique in the project
            force: delete even when there are uses (they are named afterwards)
            dry_run: only check and show what the call would change, write nothing

        """
        found = self._definition(target)
        rel, symbol = self._file_and_symbol(found)
        return self._run(
            found,
            lambda: self._box.delete_symbol(rel, symbol, force),
            dry_run=dry_run,
        )

    def delete_file(
        self,
        target: str,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Delete a Python file (.py, .pyi) of the project (undo_changes brings it back) and name the files that import it; a deletion that breaks the types of a file that uses it is refused.

        Folders are not deleted. Files that look like credentials are never touched.

        Args:
            target: the Python file, relative to the project
            dry_run: only show what the call would delete, write nothing

        """
        found = self._file(target, "delete_file")
        return self._run(
            found,
            lambda: self._box.delete_file(found.rel),
            dry_run=dry_run,
        )

    def move_file(
        self,
        target: str,
        new: str,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Move or rename a Python file and fix the imports of the other files (relative ones too) and the relative imports of the file itself; anything else that names the old name stays and is listed.

        With a definition as `target` (`path.py:name`) only that function or class moves into the file `new`, with the imports it needs. All or nothing; undo_changes takes it back.

        Args:
            target: the Python file to move, or a function or class of it (`path.py:name`, module level) to move into another file
            new: the new place (a new file, or for a definition an existing module)
            dry_run: only check and show what the call would change, write nothing (a moved file is created for a moment so that the files that import it can be checked)

        """
        found = self._box.resolve_target(target, write=True)
        if found.kind == targets.SYMBOL:
            rel, symbol = self._file_and_symbol(found)
        elif found.kind == targets.FILE:
            rel, symbol = found.rel, ""
        else:
            raise self._needs(target, "move_file", "a Python file or a definition")
        return self._run(
            found,
            lambda: self._box.move_file(rel, new, symbol),
            dry_run=dry_run,
        )

    def rename_symbol(
        self,
        target: str,
        new: str,
        by_name: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
        scope: str = "",
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Rename a definition and its references, all or nothing: every changed file passes the write gate, or nothing is written.

        Default: only the references that belong to exactly this definition (the language server, else the scopes of the syntax), so a method is renamed together with its overrides and its calls, and a second function of the same name stays. With `by_name` every identifier of that name in the code is renamed (use it when the receiver cannot be told, or the name is defined several times and all should change). Only code is renamed: strings, comments, docstrings, templates and other files are not touched; the answer says so, search them with `grep`. A name that already exists in the same scope is refused.

        Args:
            target: the definition: `path.py:Class.method`, or its name when that is unique in the project
            new: the new name (a valid identifier that is no keyword)
            by_name: rename every identifier of that name, not only this definition
            scope: optional, limit the rename to this file or folder
            dry_run: only check and show the places and files the rename would change, write nothing

        """
        found = self._definition(target, twins_ok=True)
        rel, record = found.matches[0]
        mode = "by_name" if by_name else "symbol"
        return self._run(
            found,
            lambda: self._box.rename_symbol(f"{rel}:{record['q']}", new, scope, mode),
            dry_run=dry_run,
        )

    def replace_in_files(
        self,
        scope: str,
        old: str,
        new: str,
        regex: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
        expected: int = 0,
        hits: str = "",
    ) -> str:
        r"""Replace a pattern in all Python files in `scope` (a hit in another file refuses the whole call), all or nothing; every file goes through the write gate. dry_run=true shows the numbered hits as a diff and writes nothing.

        Args:
            scope: a folder, a file name pattern (*.py) or, with a slash, a path pattern from the project folder (docs/*.md, src/**/*.py; ** is any number of folders); comma for several; empty: every Python file
            old: the text to find, or a regular expression with regex
            new: the new text (with regex it may contain \1)
            regex: `old` is a regular expression and `new` may contain \1
            dry_run: only show the hits, write nothing
            expected: the expected number of hits; if it differs nothing happens
            hits: only these hits, for example 1,3-5 (numbers from dry_run)

        """
        mode = "regex" if regex else "literal"
        return self._box.replace_in_files(
            pattern=old,
            replacement=new,
            glob=self._glob(scope),
            mode=mode,
            dry_run=dry_run,
            expected_count=expected,
            hits=hits,
        )

    def apply_patch(
        self,
        patch: str,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Apply a unified diff of Python files (git diff; several files and new files with /dev/null are fine), all or nothing: every file goes through the write gate, a refusal names the file and the hunk.

        Args:
            patch: the diff (diff --git / --- a/path / +++ b/path / @@ sections); context and removed lines must stand in the file exactly like this
            dry_run: only check and show what the diff would change, write nothing

        """
        return self._plain(lambda: self._box.apply_patch(patch), dry_run=dry_run)

    def apply_changes(
        self,
        ops: str,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Make several changes in one call, all or nothing; the check runs once per file at the end. At most 20 changes in 10 files; later changes build on earlier ones.

        Args:
            ops: JSON list of objects with tool (replace_symbol, replace_in_symbol, add_code, delete_symbol, edit_file, write_file), target (a path, or `path.py:Class.method` for a definition) and the fields of that tool, for example [{"tool":"replace_symbol","target":"a.py:A.f","new":"..."}]
            dry_run: only check and show what the changes would do to each file, write nothing

        """
        changes = self._old_changes(ops)
        return self._plain(lambda: self._box.apply_changes(changes), dry_run=dry_run)

    def undo_changes(
        self,
        count: int = 1,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Take back the last changes the write tools made (newest first); a file that was changed differently since stays untouched.

        Only changes made since the server started can be taken back. Use it when a change turned out wrong; the answer names the files that were put back.

        Args:
            count: how many changes to take back (1 to 10)
            dry_run: only show what would be taken back, as a diff, write nothing

        """
        return self._plain(lambda: self._box.undo_changes(count), dry_run=dry_run)

    def replace_lines(
        self,
        target: str,
        start_line: int,
        end_line: int,
        new: str,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Replace the lines start_line to end_line (1-based, inclusive) of a Python file that was read with code_read first; only when the symbol tools do not fit.

        Args:
            target: the Python file, relative to the project
            start_line: the first line to replace
            end_line: the last line to replace
            new: the new text for these lines
            dry_run: only check and show what the call would change, write nothing

        """
        found = self._file(target, "replace_lines")
        return self._run(
            found,
            lambda: self._box.replace_lines(found.rel, start_line, end_line, new),
            dry_run=dry_run,
        )

    def delete_lines(
        self,
        target: str,
        start_line: int,
        end_line: int,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Delete the lines start_line to end_line (1-based, inclusive) of a Python file that was read with code_read first.

        Args:
            target: the Python file, relative to the project
            start_line: the first line to delete
            end_line: the last line to delete
            dry_run: only check and show what the call would change, write nothing

        """
        found = self._file(target, "delete_lines")
        return self._run(
            found,
            lambda: self._box.delete_lines(found.rel, start_line, end_line),
            dry_run=dry_run,
        )

    def insert_at_line(
        self,
        target: str,
        line: int,
        new: str,
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        """Insert text before the line `line` (1-based; the number of lines plus 1 appends) in a Python file that was read with code_read first.

        Args:
            target: the Python file, relative to the project
            line: the line the text goes before
            new: the text to insert
            dry_run: only check and show what the call would change, write nothing

        """
        found = self._file(target, "insert_at_line")
        return self._run(
            found,
            lambda: self._box.insert_at_line(found.rel, line, new),
            dry_run=dry_run,
        )

    # --- resolving and answering ---

    def _definition(self, target: str, *, twins_ok: bool = False) -> Resolved:
        """Resolve a target that must name one definition (a write refuses a name that several definitions have)."""
        found = self._box.resolve_target(target, write=True, twins_ok=twins_ok)
        if found.kind != targets.SYMBOL:
            raise self._needs(target, "this tool", "a definition: path.py:Class.method")
        return found

    def _file(self, target: str, tool: str) -> Resolved:
        """Resolve a target that must name a file."""
        found = self._box.resolve_target(target, write=True)
        if found.kind != targets.FILE:
            raise self._needs(target, tool, "a file")
        return found

    def _file_and_symbol(self, found: Resolved) -> tuple[str, str]:
        """Return the file and the symbol of a resolved definition as the toolbox takes them (`Article.title#2` when the file has the name twice)."""
        rel, record = found.matches[0]
        if len(found.matches) > 1:
            return rel, record["q"]
        index = self._box.index.refresh(rel)
        pool = [*index["symbols"], *index.get("variables", [])]
        same = sorted((s for s in pool if s["q"] == record["q"]), key=lambda s: s["l"])
        number = same.index(record) + 1 if record in same else 1
        return rel, record["q"] + (f"#{number}" if len(same) > 1 else "")

    @staticmethod
    def _echo(found: Resolved) -> str:
        """Return the line that says what the target was: the file, or the definition with its lines."""
        if found.kind == targets.SYMBOL:
            rel, record = found.matches[0]
            return f"Target: {rel}:{record['q']} (lines {record['l']}-{record['e']})"
        return f"Target: {found.rel}"

    def _run(
        self,
        found: Resolved | str,
        call: Callable[[], str],
        *,
        dry_run: bool = False,
    ) -> str:
        """Run the call of the toolbox; the answer, a refusal text and the message of a `ToolError` start with the line that says what the target was (the answer of a preview starts with its mark, and the line comes next)."""
        echo = found if isinstance(found, str) else self._echo(found)
        self._box.preview = dry_run
        try:
            text = str(call())
        except ToolError as error:
            msg = f"{echo}\n{error}"
            raise ToolError(msg) from None
        finally:
            self._box.preview = False
        if text.startswith(PREVIEW_MARK):
            first, _, rest = text.partition("\n")
            return f"{first}\n{echo}\n{rest}"
        return f"{echo}\n{text}"

    def _plain(self, call: Callable[[], str], *, dry_run: bool) -> str:
        """Run a call of the toolbox that has no single target: its answer as it is, or the preview."""
        self._box.preview = dry_run
        try:
            return str(call())
        finally:
            self._box.preview = False

    @staticmethod
    def _needs(target: str, tool: str, what: str) -> ToolError:
        """Return the refusal for a target of the wrong kind."""
        msg = f"{tool} needs {what} as target; {target!r} is not one. {selector.TARGET_HELP}"
        return ToolError(msg)

    def _new_python_file(self, target: str, error: ToolError) -> str:
        """Return the path of a Python file that does not exist yet; re-raise `error` when the target is anything else."""
        parsed = selector.parse(target)
        path = parsed.path or parsed.text
        if (
            parsed.kind in {selector.BARE, selector.PATH}
            and PYTHON_PATH.search(path)
            and str(error).startswith("There is no")
        ):
            return path
        raise error

    def _glob(self, scope: str) -> str:
        """Return the file name pattern of `replace_in_files` for a scope: a folder becomes all its Python files."""
        text = scope.strip()
        if not text:
            return "*.py"
        if not any(char in text for char in "*?[,"):
            rel = self._box.files.rel(text)
            if self._box.files.is_dir(rel):
                return f"{rel}/**/*.py"
        return text

    # --- the batch ---

    def _old_changes(self, ops: str) -> str:
        """Return the changes of `apply_changes` in the fields the toolbox takes (`target` becomes `path` and `symbol`, the names of the vocabulary become those of the toolbox); a change without `target` is refused."""
        try:
            data: Any = json.loads(ops) if isinstance(ops, str) else ops
        except ValueError:
            return ops
        if not isinstance(data, list):
            return ops
        changes = []
        for number, item in enumerate(data, 1):
            if isinstance(item, dict) and "target" not in item:
                msg = f"Change {number} needs a `target`: a path, or `path.py:Class.method` for a definition. Nothing was written."
                raise ToolError(msg)
            changes.append(self._old_change(item) if isinstance(item, dict) else item)
        return json.dumps(changes)

    def _old_change(self, item: dict[str, Any]) -> dict[str, Any]:
        """Return one change with `target` as the toolbox takes it. Nothing is looked up: the files may not exist yet at this step of the batch."""
        tool = str(item.get("tool", ""))
        parsed = selector.parse(str(item["target"]))
        fields = BATCH_FIELDS.get(tool, {})
        old: dict[str, Any] = {"tool": tool}
        for name, value in item.items():
            if name in {"tool", "target", "regex"}:
                continue
            old[fields.get(name, name)] = value
        if item.get("regex"):
            old["mode"] = "regex"
        if parsed.kind == selector.SYMBOL:
            old["path"], old["symbol"] = parsed.path, parsed.symbol
        elif tool in BATCH_SYMBOL_TOOLS:
            msg = f"{tool} in a batch needs a definition as target: path.py:Class.method. {selector.TARGET_HELP}"
            raise ToolError(msg)
        else:
            old["path"] = parsed.path or parsed.text
        return old


#: the names of the tools of this class
SURFACE_TOOLS: Final = frozenset(
    name
    for name, member in vars(WriteSurface).items()
    if not name.startswith("_") and callable(member)
)


def bind(short: str, box: Toolbox) -> object:
    """Return the object that has the tool `short`: the write surface or the read surface for their tools, else the toolbox."""
    if short in SURFACE_TOOLS:
        return WriteSurface(box)
    if short in READ_SURFACE_TOOLS:
        return ReadSurface(box)
    return box
