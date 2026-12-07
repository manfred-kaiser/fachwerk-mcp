# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tools that change files: `edit_file`, `write_file`, `apply_changes`, `replace_in_files`, `apply_patch` and the tools by line number.

Every tool plans its change on the text in memory and hands it to the write gate (`write`, `_run_plan`, `_batch_verdicts`, `_batch_commit`; owned by `writing.py` and
`batch.py`). A change over several files is all or nothing: one blocked file blocks the whole call and nothing is written. Files that look like credentials
(`FileAccess.is_secret`) are never changed, and a whole-file write or a line edit is refused for a file that changed since the model read it (`FileAccess.stale`).
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from fachwerk_mcp.code.findings import PYTHON_SUFFIXES
from fachwerk_mcp.code.patch import PatchError, apply_hunks, created_text, parse_patch
from fachwerk_mcp.code.pyast import MODULE_UNIT, node_span, parent_unit, structure_diff
from fachwerk_mcp.code.regex_edit import (
    RegexError,
    check_mode,
    expand_all,
    match_lines,
    regex_matches,
    regex_replace,
)
from fachwerk_mcp.code.replace import (
    MAX_HITS,
    PREVIEW_HITS,
    PREVIEW_MARK,
    ReplaceError,
    apply_hits,
    find_replace_hits,
    preview_hit,
    select_numbers,
)
from fachwerk_mcp.code.search import source_lines
from fachwerk_mcp.code.toolbox.constants import (
    MAX_BATCH_FILES,
    MAX_REPLACE_FILES,
    NOTHING_WRITTEN,
)
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    clip,
    missing_text_hint,
    occurrences,
    parse_changes,
    tolerant_matches,
)
from fachwerk_mcp.code.toolbox.plans import Plan
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

if TYPE_CHECKING:
    import re

    from fachwerk_mcp.code.gate_verdict import Verdict
    from fachwerk_mcp.code.patch import FilePatch
    from fachwerk_mcp.code.replace import Hit

#: the most characters of the blocked files a refusal lists
#: most files of another kind that the refusal of `replace_in_files` names
OTHER_FILES_SHOWN = 5
BLOCKED_LIMIT = 1500
#: the most characters of the preview of `replace_in_files`
PREVIEW_LIMIT = 6000


class FileEdits(ToolboxSurface):  # pylint: disable=too-many-public-methods
    """The tools that change files (a mixin of `Toolbox`)."""

    # -- one file: a text, a whole file
    def edit_file(
        self,
        path: str,
        old_string: str,
        new_string: str,
        mode: str = "literal",
        allow_multiple: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
    ) -> str:
        r"""Change Python files only with the write tools, not an editor or shell: only they check. Replace a piece of text (exactly once, or every occurrence with allow_multiple) in a Python file (.py, .pyi).

        Args:
            path: the Python file, relative to the project
            old_string: the text to replace, or a pattern with mode regex
            new_string: the new text (with mode regex it may contain \1)
            mode: literal or regex (old_string is a pattern, new_string may contain \1)
            allow_multiple: replace every place the text occurs (or every match with regex), not only a single one

        """
        rel = self.files.rel(path)
        self._refuse_secret(rel, "changed")
        self._require_python(rel, "edit_file")
        before = self.files.read(rel)
        return self._run_plan(
            rel,
            before,
            self._plan_edit_file(
                rel,
                before,
                path,
                old_string,
                new_string,
                mode,
                allow_multiple,
            ),
        )

    def _refuse_secret(self, rel: str, verb: str) -> None:
        """Refuse a file that looks like a credentials file."""
        if self.files.is_secret(rel):
            msg = f"This file looks like a credentials file and is not {verb}. Continue without it; the user changes it themselves."
            raise ToolError(msg)

    def _plan_edit_file(
        self,
        rel: str,
        before: str,
        shown: str,
        old_string: str,
        new_string: str,
        mode: str = "literal",
        allow_multiple: bool = False,  # noqa: FBT001, FBT002 - repeats the tool
    ) -> Plan | str:
        """Plan the replacement of a text in the text `before` (a Python file: anchored to the definition around it); `mode="regex"` takes `old_string` as a pattern."""
        try:
            by_regex = check_mode(mode) == "regex"
        except RegexError as error:
            return str(error)
        if by_regex:
            return self._plan_regex_edit(
                rel,
                before,
                shown,
                old_string,
                new_string,
                allow_multiple=allow_multiple,
            )
        return self._plan_literal_edit(
            rel,
            before,
            shown,
            old_string,
            new_string,
            allow_multiple=allow_multiple,
        )

    def _plan_regex_edit(
        self,
        rel: str,
        before: str,
        shown: str,
        pattern: str,
        replacement: str,
        *,
        allow_multiple: bool,
    ) -> Plan | str:
        """Plan the replacement of the matches of a pattern (exactly one match, or all with `allow_multiple`)."""
        try:
            found = regex_matches(
                before,
                pattern,
                shown,
                allow_multiple=allow_multiple,
            )
            lines = match_lines(before, found)
            after = regex_replace(before, found, expand_all(found, replacement))
        except RegexError as error:
            return str(error)
        return Plan(
            after,
            self._regex_anchor(rel, before, found),
            note=f"{len(found)} places replaced (line {', '.join(str(n) for n in lines[:10])}).",
        )

    def _plan_literal_edit(
        self,
        rel: str,
        before: str,
        shown: str,
        old_string: str,
        new_string: str,
        *,
        allow_multiple: bool = False,
    ) -> Plan | str:
        """Plan the replacement of an exact text that occurs once (every occurrence with `allow_multiple`); a text that matches only after adjusting the formatting is taken when it is unambiguous."""
        found_count = before.count(old_string) if old_string else 0
        if found_count == 0:
            spans = tolerant_matches(before, old_string) if old_string.strip() else []
            if len(spans) > 1:
                return f"old_string matches {len(spans)} places in {shown} once the formatting is adjusted. Nothing was written. Name exactly one place (more surrounding text)."
            if not spans:
                return (
                    f"old_string does not occur in {shown}. Nothing was written."
                    + missing_text_hint(before, old_string)
                )
            first, last = spans[0]
            line = before.count("\n", 0, first) + 1
            after = before[:first] + new_string + before[last:]
            return Plan(
                after,
                self._insertion_anchor(
                    before, after, self._anchor(rel, before, first, last - first)
                ),
                note=f"Note: old_string matched only after adjusting the formatting (spaces, line breaks, commas); the place from line {line} was replaced.",
            )
        if found_count > 1:
            if not allow_multiple:
                return f"old_string occurs {found_count} times in {shown}. Nothing was written. Name exactly one place (more surrounding text), or set allow_multiple=true to replace all {found_count}."
            places = occurrences(before, old_string)
            lines = [before.count("\n", 0, at) + 1 for at in places]
            return Plan(
                before.replace(old_string, new_string),
                self._places_anchor(rel, before, places, len(old_string)),
                note=f"{found_count} places replaced (line {', '.join(str(n) for n in lines[:10])}).",
            )
        after = before.replace(old_string, new_string, 1)
        return Plan(
            after,
            self._insertion_anchor(
                before,
                after,
                self._anchor(rel, before, before.index(old_string), len(old_string)),
            ),
        )

    @staticmethod
    def _insertion_anchor(
        before: str, after: str, anchor: tuple[str, str] | None
    ) -> tuple[str, str] | None:
        """Return what an edit may change: the anchor, or the container of the anchor when the edit only puts new code next to the definition it names (in front of or behind it) and leaves that definition and every other one as it was.

        New code next to the definition is new definitions, or statements of the class or module around it (a field put in front of a method).
        """
        if anchor is None or anchor[0] != "subtree":
            return anchor
        try:
            changed, added, removed = structure_diff(before, after)
        except SyntaxError:
            return anchor
        parent = parent_unit(anchor[1])
        if added and not removed and all(parent_unit(q) == parent for q in added):
            others = [q for q in changed if q not in {parent, MODULE_UNIT}]
            if not others:
                return ("container", parent)
        if not added and not removed and changed == [parent]:
            return ("container", parent)
        return anchor

    def _regex_anchor(
        self,
        rel: str,
        before: str,
        found: list[re.Match[str]],
    ) -> tuple[str, str] | None:
        """Return what a regex edit with several matches may change: the definitions around the matches (`subtrees`, one name per line), or the one anchor of a single match."""
        return self._spans_anchor(
            rel,
            before,
            [(item.start(), item.end() - item.start()) for item in found],
        )

    def _places_anchor(
        self,
        rel: str,
        before: str,
        places: list[int],
        length: int,
    ) -> tuple[str, str] | None:
        """Return what an edit of several places of one text may change (as for a regex edit)."""
        return self._spans_anchor(rel, before, [(at, length) for at in places])

    def _spans_anchor(
        self,
        rel: str,
        before: str,
        spans: list[tuple[int, int]],
    ) -> tuple[str, str] | None:
        """Return the definitions around the spans (offset, length) of a text: `subtrees` (one name per line), or the one anchor of a single span."""
        anchors = [self._anchor(rel, before, at, length) for at, length in spans]
        names = sorted({a[1] for a in anchors if a is not None})
        if not names:
            return None
        if len(names) == 1:
            return next(a for a in anchors if a is not None)
        return ("subtrees", "\n".join(names))

    @staticmethod
    def _anchor(
        rel: str,
        before: str,
        offset: int,
        length: int,
    ) -> tuple[str, str] | None:
        """Return the part of a Python file a text edit may change: the innermost definition around the text (`subtree`), else the module level (`container`). None for other files.

        A text that reaches over several places (the last line of a class and the code behind it, or the end of one class and the head of the next) names all of them: every outermost definition it touches, and the module level when it starts or ends there (`subtrees`).
        """
        if not rel.endswith(".py"):
            return None
        try:
            tree = ast.parse(before)
        except SyntaxError:
            return None
        first = before.count("\n", 0, offset) + 1
        # the last line is the one that holds the last character: a text that ends with a line break does not reach into the next line
        last = first + before.count("\n", offset, max(offset, offset + length - 1))
        spans = FileEdits._definition_spans(tree)
        whole = FileEdits._around(spans, first, last)
        if whole is not None:
            return ("subtree", whole)
        touched = {qual for start, end, qual in spans if start <= last and first <= end}
        names = {qual for qual in touched if parent_unit(qual) not in touched}
        if (
            FileEdits._around(spans, first, first) is None
            or FileEdits._around(spans, last, last) is None
        ):
            names.add(MODULE_UNIT)
        if names <= {MODULE_UNIT}:
            return ("container", MODULE_UNIT)
        return ("subtrees", "\n".join(sorted(names)))

    @staticmethod
    def _definition_spans(tree: ast.Module) -> list[tuple[int, int, str]]:
        """Return the first line, the last line and the qualified name of every function and class of a module, methods too (decorators count to the first line)."""
        spans: list[tuple[int, int, str]] = []

        def walk(body: list[ast.stmt], prefix: str) -> None:
            for node in body:
                if isinstance(
                    node,
                    ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
                ):
                    start, end = node_span(node)
                    qual = prefix + node.name
                    spans.append((start, end, qual))
                    if isinstance(node, ast.ClassDef):
                        walk(node.body, qual + ".")

        walk(tree.body, "")
        return spans

    @staticmethod
    def _around(spans: list[tuple[int, int, str]], low: int, high: int) -> str | None:
        """Return the smallest definition that holds the lines `low` to `high`."""
        found = [
            (end - start, qual)
            for start, end, qual in spans
            if start <= low and high <= end
        ]
        return min(found)[1] if found else None

    def write_file(self, path: str, content: str) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Create a new Python file (.py, .pyi). Change existing Python code with replace_symbol instead.

        Args:
            path: the new Python file, relative to the project
            content: the whole text of the file

        """
        rel = self.files.rel(path)
        self._refuse_secret(rel, "written")
        self._require_python(rel, "write_file")
        before = self.files.read(rel) if self.files.exists(rel) else ""
        self._check_overwrite(rel, before)
        return self.write(rel, before, content)

    def _check_overwrite(self, rel: str, before: str) -> None:
        """Refuse a whole-file write over an existing file that was not read, is stale or is Python code."""
        if before and rel.endswith(".py"):
            msg = (
                f"{rel} exists already: do not rewrite existing Python code as a whole file, change it with replace_symbol, "
                "replace_in_symbol or add_code (the check then holds everything else unchanged)."
            )
            raise ToolError(msg)
        if before and rel not in self.files.seen:
            msg = f"{rel} exists already and you have not read it. Read it with code_read first (or change it in a targeted way with code_edit_file); nothing was written."
            raise ToolError(msg)
        if before and self.files.stale(rel):
            msg = f"{rel} has changed since you read it (perhaps by the user in an editor). Read it again; nothing was written."
            raise ToolError(msg)

    # -- several changes, all or nothing
    def apply_changes(self, changes: str) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Make several changes in one call, all or nothing; the check runs once per file at the end. At most 20 changes in 10 files; later changes build on earlier ones.

        Args:
            changes: JSON list of objects with tool (replace_symbol, replace_in_symbol, add_code, delete_symbol, edit_file, write_file), path and the fields of that tool, for example [{"tool":"replace_symbol","path":"a.py","symbol":"A.f","new_source":"..."}]

        """
        items = parse_changes(changes)
        targets = [self._batch_target(n, item) for n, item in enumerate(items, 1)]
        files = list(dict.fromkeys(targets))
        if len(files) > MAX_BATCH_FILES:
            msg = f"The changes concern {len(files)} files, at most {MAX_BATCH_FILES} per call. Split them into several calls. Nothing was written."
            raise ToolError(msg)
        texts: dict[str, str] = {}
        original: dict[str, str] = {}
        intended: dict[str, dict[str, str]] = {rel: {} for rel in files}
        numbers: dict[str, list[int]] = {rel: [] for rel in files}
        notes: list[str] = []
        for number, (item, rel) in enumerate(zip(items, targets, strict=True), 1):
            try:
                fresh = rel not in texts
                if fresh:
                    texts[rel] = original[rel] = self._batch_load(rel, item["tool"])
                note = self._batch_step(
                    rel,
                    texts,
                    intended[rel],
                    item,
                    fresh=fresh,
                )
            except (ToolError, SyntaxError, ValueError) as error:
                shown = item.get("symbol") or item["path"]
                reason = NOTHING_WRITTEN.sub("", str(error)).strip()
                msg = (
                    f"Change {number} of {len(items)} ({item['tool']} {shown}) refused: {reason} "
                    "Nothing was written, the other changes are not applied either; all files are unchanged."
                )
                raise ToolError(msg) from None
            numbers[rel].append(number)
            if note:
                notes.append(f"Change {number}: {note}")
        verdicts = self._batch_verdicts(files, original, texts, intended)
        self._refuse_blocked(verdicts, numbers)
        return self._batch_commit(
            files,
            original,
            verdicts,
            f"{len(items)} changes in {len(files)} files applied (checked once per file at the end).",
            notes,
        )

    @staticmethod
    def _refuse_blocked(
        verdicts: dict[str, Verdict],
        numbers: dict[str, list[int]] | None = None,
    ) -> None:
        """Raise `ToolError` listing every file the gate blocked (all or nothing); `numbers` names the changes of each file."""
        rows = []
        for rel, verdict in verdicts.items():
            if verdict.blocked:
                which = (
                    f" (changes {', '.join(map(str, numbers[rel]))})" if numbers else ""
                )
                rows.append(f"- {rel}{which}: {verdict.blocked}")
        if rows:
            msg = "Nothing was written (all or nothing), the check refuses:\n" + clip(
                "\n".join(rows), BLOCKED_LIMIT
            )
            raise ToolError(msg)

    # -- search and replace over files
    def replace_in_files(
        self,
        pattern: str,
        replacement: str,
        glob: str = "*.py",
        mode: str = "literal",
        dry_run: bool = False,  # noqa: FBT001, FBT002 - a parameter of the tool
        expected_count: int = 0,
        hits: str = "",
    ) -> str:
        r"""Replace a pattern in all Python files matching glob (a hit in another file refuses the whole call), all or nothing; every file goes through the write gate. dry_run=true shows the numbered hits as a diff and writes nothing.

        Args:
            pattern: the text to find, or a regular expression with mode regex
            replacement: the new text (with mode regex it may contain \1)
            glob: file name pattern (*.py) or, with a slash, a path pattern from the project folder (docs/*.md, src/**/*.py; ** is any number of folders); comma for several
            mode: literal or regex (\1 in the replacement)
            dry_run: only show the hits, write nothing
            expected_count: the expected number of hits; if it differs nothing happens
            hits: only these hits, for example 1,3-5 (numbers from dry_run)

        """
        try:
            return self._replace_run(
                pattern,
                replacement,
                glob,
                check_mode(mode) == "regex",
                dry_run=dry_run,
                expected_count=expected_count,
                hits=hits,
            )
        except (ReplaceError, RegexError) as error:
            raise ToolError(str(error)) from None

    def _find_hits(
        self,
        pattern: str,
        replacement: str,
        glob: str,
        *,
        by_regex: bool,
    ) -> tuple[dict[str, list[Hit]], dict[str, str], int]:
        """Search the files of the glob (never a secret file): return the numbered hits by file, the texts of the files with hits and the number of files searched; `ReplaceError` when the pattern is too broad."""
        found: dict[str, list[Hit]] = {}
        texts: dict[str, str] = {}
        searched = 0
        for rel in self._search_files(["."], glob or "*.py", ""):
            if self.files.is_secret(rel):
                continue
            try:
                text = self.files.read(rel)
            except ToolError:
                continue
            searched += 1
            number = 1 + sum(len(items) for items in found.values())
            items = find_replace_hits(
                rel,
                text,
                pattern,
                replacement,
                regex=by_regex,
                first_number=number,
            )
            if items:
                found[rel], texts[rel] = items, text
            if number + len(items) > MAX_HITS:
                msg = f"More than {MAX_HITS} hits: the pattern is too broad. Nothing was written. Give a more precise pattern or a narrower glob."
                raise ReplaceError(msg)
        return found, texts, searched

    def _replace_run(
        self,
        pattern: str,
        replacement: str,
        glob: str,
        by_regex: bool,  # noqa: FBT001 - decided by the caller from `mode`
        *,
        dry_run: bool,
        expected_count: int,
        hits: str,
    ) -> str:
        """Run `replace_in_files` for a decided mode; `ReplaceError` and `RegexError` carry the refusals."""
        found, texts, searched = self._find_hits(
            pattern,
            replacement,
            glob,
            by_regex=by_regex,
        )
        others = [rel for rel in found if not rel.endswith(PYTHON_SUFFIXES)]
        if others:
            shown = ", ".join(others[:OTHER_FILES_SHOWN]) + (
                " ..." if len(others) > OTHER_FILES_SHOWN else ""
            )
            msg = (
                f"replace_in_files changes only Python files (.py, .pyi); the pattern also has hits in {shown}. "
                "Nothing was written, no file was changed. Narrow the glob to Python files (*.py); change other files with the tools of your client."
            )
            raise ReplaceError(msg)
        total = sum(len(items) for items in found.values())
        if not total:
            return f"No hits ({searched} files matching {glob or '*.py'} searched). Nothing was written. Check the pattern and the glob."
        if expected_count and total != expected_count:
            msg = f"The pattern has {total} hits in {len(found)} files, {expected_count} were expected. Nothing was written. Look at them with dry_run=true."
            raise ReplaceError(msg)
        chosen = select_numbers(hits, total)
        if dry_run:
            return self._replace_preview(found, texts, chosen, total)
        original: dict[str, str] = {}
        changed: dict[str, str] = {}
        for rel, items in found.items():
            picked = [h for h in items if h.number in chosen]
            if picked:
                original[rel] = texts[rel]
                changed[rel] = apply_hits(texts[rel], picked)
        return self._replace_commit(original, changed, len(chosen))

    @staticmethod
    def _replace_preview(
        found: dict[str, list[Hit]],
        texts: dict[str, str],
        chosen: set[int],
        total: int,
    ) -> str:
        """Build the preview of `replace_in_files`: the numbered hits as diff lines, those not chosen marked as skipped."""
        rows: list[str] = []
        shown = 0
        for rel, items in found.items():
            for hit in items:
                if shown >= PREVIEW_HITS:
                    break
                shown += 1
                lines = preview_hit(texts[rel], hit)
                if hit.number not in chosen:
                    lines[0] += " (not selected)"
                rows.extend(lines)
        head = (
            f"{PREVIEW_MARK}: {total} hits in {len(found)} files, {len(chosen)} selected. "
            f'With hits="1,3-5" only certain hits, with expected_count={total} against deviations.'
        )
        more = f"\n(and {total - shown} more hits)" if total > shown else ""
        return clip(head + "\n" + "\n".join(rows) + more, PREVIEW_LIMIT)

    def _replace_commit(
        self,
        original: dict[str, str],
        changed: dict[str, str],
        count: int,
    ) -> str:
        """Check the changed files of `replace_in_files` through the gate and write them all or none."""
        files = list(changed)
        if len(files) > MAX_REPLACE_FILES:
            msg = f"That concerns {len(files)} files, at most {MAX_REPLACE_FILES} per call. Split it into several calls with a narrower glob. Nothing was written."
            raise ToolError(msg)
        verdicts = self._batch_verdicts(files, original, changed)
        self._refuse_blocked(verdicts)
        return self._batch_commit(
            files,
            original,
            verdicts,
            f"{count} hits replaced in {len(files)} files (checked once per file at the end).",
            [],
        )

    # -- the tools by line number
    def _require_read(self, rel: str, tool: str) -> str:
        """Return the text of a Python file a line tool works on: it must have been read (`code_read`) and not changed since."""
        self._refuse_secret(rel, "changed")
        self._require_python(rel, tool)
        if rel not in self.files.seen:
            msg = f"{rel} has not been read yet: line numbers are only right for the state that was read. Read it with code_read first. Nothing was written."
            raise ToolError(msg)
        if self.files.stale(rel):
            msg = f"{rel} has changed since you read it (perhaps by the user in an editor). Read it again so that the line numbers are right. Nothing was written."
            raise ToolError(msg)
        return self.files.read(rel)

    def _plan_lines(
        self,
        rel: str,
        before: str,
        first: int,
        last: int,
        new_text: str,
    ) -> Plan | str:
        """Plan replacing the lines `first`..`last` (1-based, `last` = `first - 1` inserts before `first`) by `new_text`; a Python file is anchored to the definition around the lines."""
        lines = source_lines(before)
        if first < 1 or last < first - 1 or last > len(lines) or first > len(lines) + 1:
            return f"Lines {first} to {last} do not exist ({rel} has {len(lines)} lines). Nothing was written. Check the lines with code_read and give them again."
        new = new_text.removesuffix("\n").split("\n") if new_text else []
        after = "\n".join([*lines[: first - 1], *new, *lines[last:]])
        after += "\n" if after and (before.endswith("\n") or not lines) else ""
        row = min(first, len(lines)) if lines else 1
        offset = sum(len(item) + 1 for item in lines[: row - 1])
        length = max(
            sum(len(item) + 1 for item in lines[row - 1 : max(last, row)]) - 1,
            0,
        )
        return Plan(after, self._anchor(rel, before, offset, length))

    def _run_lines(self, rel: str, before: str, plan: Plan | str) -> str:
        """Write a plan of a line tool; afterwards the file has to be read again (the line numbers have moved)."""
        text = self._run_plan(rel, before, plan)
        if isinstance(plan, Plan) and not self.preview:
            self.files.seen.pop(rel, None)
            text += (
                " The line numbers have moved: code_read before the next line change."
            )
        return text

    def replace_lines(
        self,
        path: str,
        start_line: int,
        end_line: int,
        new_text: str,
    ) -> str:
        """Replace the lines start_line to end_line (1-based, inclusive) of a Python file that was read with code_read first; only when the symbol tools do not fit.

        Args:
            path: the file, relative to the project
            start_line: the first line to replace
            end_line: the last line to replace
            new_text: the new text for these lines

        """
        rel = self.files.rel(path)
        before = self._require_read(rel, "replace_lines")
        return self._run_lines(
            rel,
            before,
            self._plan_lines(rel, before, start_line, end_line, new_text),
        )

    def delete_lines(self, path: str, start_line: int, end_line: int) -> str:
        """Delete the lines start_line to end_line (1-based, inclusive) of a Python file that was read with code_read first.

        Args:
            path: the file, relative to the project
            start_line: the first line to delete
            end_line: the last line to delete

        """
        rel = self.files.rel(path)
        before = self._require_read(rel, "delete_lines")
        return self._run_lines(
            rel,
            before,
            self._plan_lines(rel, before, start_line, end_line, ""),
        )

    def insert_at_line(self, path: str, line: int, new_text: str) -> str:
        """Insert new_text before the line `line` (1-based; the number of lines plus 1 appends) in a Python file that was read with read_file first.

        Args:
            path: the file, relative to the project
            line: the line the text goes before
            new_text: the text to insert

        """
        rel = self.files.rel(path)
        before = self._require_read(rel, "insert_at_line")
        return self._run_lines(
            rel,
            before,
            self._plan_lines(rel, before, line, line - 1, new_text),
        )

    # -- a unified diff
    def apply_patch(self, patch: str) -> str:
        """Apply a unified diff of Python files (git diff; several files and new files with /dev/null are fine), all or nothing: every file goes through the write gate, a refusal names the file and the section.

        Args:
            patch: the diff (diff --git / --- a/path / +++ b/path / @@ sections); context and removed lines must stand in the file exactly like this

        """
        try:
            entries = parse_patch(patch)
        except PatchError as error:
            msg = f"The diff cannot be read: {error} Nothing was written."
            raise ToolError(msg) from None
        original: dict[str, str] = {}
        texts: dict[str, str] = {}
        for entry in entries:
            rel = self.files.rel(entry.path)
            try:
                original[rel], texts[rel] = self._patched_text(rel, entry, texts)
            except (PatchError, ToolError, SyntaxError) as error:
                msg = f"File {rel}: {NOTHING_WRITTEN.sub('', str(error)).strip()} Nothing was written, all files are unchanged."
                raise ToolError(msg) from None
        files = list(texts)
        if len(files) > MAX_BATCH_FILES:
            msg = f"The diff concerns {len(files)} files, at most {MAX_BATCH_FILES} per call. Split it into several calls. Nothing was written."
            raise ToolError(msg)
        verdicts = self._batch_verdicts(files, original, texts)
        self._refuse_blocked(verdicts)
        return self._batch_commit(
            files,
            original,
            verdicts,
            f"Diff applied: {len(files)} files (checked once per file at the end).",
            [],
        )

    def _patched_text(
        self,
        rel: str,
        entry: FilePatch,
        texts: dict[str, str],
    ) -> tuple[str, str]:
        """Return (old text, new text) of one file of a diff; `PatchError` or `ToolError` says why it does not fit."""
        if rel in texts:
            msg = "The file occurs several times in the diff. Put all sections of a file under one file header."
            raise ToolError(msg)
        if entry.binary:
            msg = "apply_patch does not take binary files. Hand in only text files as a diff."
            raise ToolError(msg)
        if entry.deleted:
            msg = "Deleting works with delete_file, not with a diff."
            raise ToolError(msg)
        if entry.renamed or (
            entry.old_path and entry.old_path != entry.new_path and not entry.created
        ):
            msg = "Renaming or moving works with move_file, not with a diff."
            raise ToolError(msg)
        self._refuse_secret(rel, "changed")
        self._require_python(rel, "apply_patch")
        exists = self.files.exists(rel)
        if entry.created:
            if exists:
                msg = f"{rel} exists already, the diff creates it anew. Build the diff against the existing text."
                raise ToolError(msg)
            before, after = "", created_text(entry)
        else:
            if not exists or self.files.is_dir(rel):
                msg = f"{rel} does not exist (outline of a folder or grep shows the path; a new file starts with --- /dev/null)."
                raise ToolError(msg)
            before = self.files.read(rel)
            after = apply_hunks(before, entry.hunks)
        if rel.endswith(PYTHON_SUFFIXES):
            try:
                ast.parse(after)
            except SyntaxError as error:
                msg = f"The result would not be valid Python ({error.msg}, line {error.lineno}). Correct the diff and try again."
                raise ToolError(msg) from None
        return before, after
