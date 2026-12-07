# Copyright 2026 Manfred Kaiser. Released under the MIT license.
# ruff: noqa: FBT001, FBT002, ARG002
# The tool methods keep the parameters of their schema (`all_findings`, `allow_multiple` are plain booleans there); `_commit` keeps the `expect` its callers pass.
"""The writing tools: `replace_symbol`, `add_code`, `replace_in_symbol` and `check`, and the two steps every write of the toolbox goes through (`write`, `_commit`).

A tool plans its edit in memory (`Plan`: the new text, what the write gate must hold it to, a note) and hands the plan to `write`, which runs the candidate through
the gate (syntax, structure, lint; all or nothing), writes the verdict's text, refreshes the index, tells the language servers and builds
the report. The report names what the gate checked, what is still open (advice) and every check that could not run.
"""

from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fachwerk_mcp.code import light, timing
from fachwerk_mcp.code.env import PythonEnv, import_notice, project_environment
from fachwerk_mcp.code.insert import (
    comment_block_start,
    future_position,
    import_block_position,
    import_only,
    missing_imports,
)
from fachwerk_mcp.code.pyast import (
    bound_names,
    find_definition,
    find_variable,
    node_span,
    parent_unit,
)
from fachwerk_mcp.code.regex_edit import (
    RegexError,
    check_mode,
    expand_all,
    match_lines,
    regex_matches,
    regex_replace,
)
from fachwerk_mcp.code.replace import PREVIEW_MARK
from fachwerk_mcp.code.search import source_lines
from fachwerk_mcp.code.toolbox.constants import (
    NOTHING_WRITTEN_TEXT,
    PLACEHOLDER_COMMENT,
)
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    intended_heads,
    missing_text_hint,
    occurrences,
    parts_of,
    tolerant_matches,
)
from fachwerk_mcp.code.toolbox.plans import Change, Plan
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

if TYPE_CHECKING:
    from fachwerk_mcp.code.gate_verdict import Verdict
    from fachwerk_mcp.code.pyast import Definition

#: what a definition is in the syntax tree (a node of one of these has a body)
DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
NOT_FOUND = (
    "{symbol} not found in {rel}. outline {rel} shows the names. "
    + NOTHING_WRITTEN_TEXT
)
WHERE_VALUES = {"before", "after", "start", "end"}
#: most lines of the diff that the preview of a write shows
PREVIEW_DIFF_LINES = 60


@dataclass
class Spot:
    """Where `add_code` puts code: the indentation, the blank lines before (`gap`, -1: depends on the text) and after (`tail`), the line index, and whether the neighbour is a variable."""

    indent: int
    gap: int
    index: int
    tail: int = 0
    is_variable: bool = False


class Writing(ToolboxSurface):
    """The writing tools and the write step they share."""

    # -- helpers of the plans
    @staticmethod
    def _tab_indented(lines: list[str], index: int, where: str) -> bool:
        """Tell whether the line next to an insertion point (`index` counts from 0; for `after` and `end` the line before it) is indented with a tab."""
        backwards = where in {"after", "end"}
        probe = index - 1 if backwards else index
        while 0 <= probe < len(lines) and not lines[probe].strip():
            probe += -1 if backwards else 1
        if not 0 <= probe < len(lines):
            return False
        line = lines[probe]
        return "\t" in line[: len(line) - len(line.lstrip())]

    @staticmethod
    def _tab_refusal(rel: str) -> str:
        """Return the refusal for a place that is indented with tabs (the tools write spaces; mixed indentation is no valid Python)."""
        return (
            f"{rel} is indented with tabs at this place, the tools write spaces. {NOTHING_WRITTEN_TEXT} "
            "Make the change with replace_in_symbol or edit_file, they change the text without indenting."
        )

    def _prepare(self, new_source: str, indent: int) -> tuple[str, bool, str]:
        """Indent (not format) code the model submitted for a place in a file; `ToolError` with the reason when it is not valid Python."""
        if PLACEHOLDER_COMMENT.search(new_source):
            msg = (
                'new_source contains a placeholder comment ("rest unchanged", "..."). '
                "Always pass the complete definition; nothing was written."
            )
            raise ToolError(msg)
        try:
            return self.gate.prepare_code(new_source, indent)
        except ValueError as exc:
            raise ToolError(str(exc)) from None

    # -- writing
    def write(
        self,
        rel: str,
        before: str,
        after: str,
        expect: tuple[str, str] | None = None,
        intended: dict[str, str] | None = None,
    ) -> str:
        """Run a result through the gate (one call: syntax, structure, lint), write it, refresh the index and the language server, remember the change for the checkpoint; return the report for the model. In a preview it stops after the gate and says what it would do."""
        verdict = self.gate.check(rel, before, after, expect, intended)
        if verdict.blocked:
            raise ToolError(verdict.blocked)
        if self.preview:
            return self._preview(rel, before, verdict)
        return self._commit(rel, before, verdict, expect)

    @staticmethod
    def _preview(rel: str, before: str, verdict: Verdict) -> str:
        """Return what a write would do, and write nothing: the report of the gate and the change as a diff (cut after `PREVIEW_DIFF_LINES` lines)."""
        after = verdict.text
        if after == before:
            return f"{PREVIEW_MARK}\nNo change: {rel} is already like this."
        diff = list(
            difflib.unified_diff(
                before.splitlines(),
                after.splitlines(),
                f"a/{rel}",
                f"b/{rel}",
                lineterm="",
                n=2,
            )
        )
        more = len(diff) - PREVIEW_DIFF_LINES
        shown = "\n".join(diff[:PREVIEW_DIFF_LINES])
        tail = f"\n[+{more} more lines]" if more > 0 else ""
        verb = "changed" if before else "created"
        return (
            f"{PREVIEW_MARK}\n{rel} would be {verb}.\n{verdict.report()}\n{shown}{tail}"
        )

    def _commit(
        self,
        rel: str,
        before: str,
        verdict: Verdict,
        expect: tuple[str, str] | None,
        *,
        follow: bool = True,
    ) -> str:
        """Write a checked text, and build the answer (with the facts about what the change touches, unless the caller adds them for several files)."""
        # a path that reaches the write in a preview is a mistake: refuse instead of writing
        if self.preview:
            msg = "A preview must not write. Nothing was written."
            raise ToolError(msg)
        after = verdict.text
        if after == before:
            return f"No change: {rel} is already like this."
        with timing.step("write"):
            self.files.write(rel, after)
        self.version += 1
        self._push_history([(rel, before or None, after)])
        self.changes.append(
            Change(rel, before or None, after, verdict.summary, verdict.card_line()),
        )
        if rel.endswith(".py"):
            with timing.step("index"):
                self.index.refresh(rel)
        with timing.step("lsp notify"):
            self._tell_servers([rel], created=not before)
        if follow:
            verdict.timing = timing.current_line()
        text = f"{rel} written.\n" + verdict.report()
        if rel.endswith(".py"):
            text += self._target_note()
        if follow and rel.endswith(".py") and before:
            with timing.step("follow-up"):
                extra = self.follow_up(self.changed_units(rel, before, after))
            if extra:
                text += "\n" + extra
        return text

    def _target_note(self) -> str:
        """Return the line with the Python version the syntax is checked against, for the first write of a Python file only (empty afterwards)."""
        if self.target_noted:
            return ""
        self.target_noted = True
        target = light.target_version(self.root)
        pin = (
            "; set requires-python in pyproject.toml to pin it"
            if target.origin == light.SERVER_PYTHON
            else ""
        )
        return f"\nSyntax checked against {target}{pin}."

    def check(
        self,
        path: str,
        all_findings: bool = False,
    ) -> str:
        """Check one file (syntax, the fixed ruff rules, security rules) without changing it; the report lists every finding, the ones that would block a write first, and the notices of checks that could not run.

        Use it before a larger edit of a file to see what is open, and after one to see what is left.

        Args:
            path: the file to check, relative to the project
            all_findings: show every finding (default: the first ten and a count by rule)

        """
        rel = self.files.rel(path)
        text = self.files.read(rel)
        verdict = self.gate.check_read_only(rel, text)
        env = project_environment(self.root)
        if env.python != self.python:  # the interpreter was given at the start
            env = PythonEnv(self.python, "given")
        hint = import_notice([f.text for f in verdict.findings], env, self.root)
        verdict.notices.append(hint or env.describe(self.root))
        limit = len(verdict.findings) if all_findings else None
        return f"{rel}: " + verdict.report(text, limit)

    def _run_plan(self, rel: str, before: str, plan: Plan | str) -> str:
        """Write a single planned edit through the gate (a plan that is a text is the refusal to give back)."""
        if isinstance(plan, str):
            return plan
        return self.write(
            rel,
            before,
            plan.after,
            plan.expect,
            plan.intended,
        ) + (f" {plan.note}" if plan.note else "")

    # -- replace_symbol
    def replace_symbol(self, path: str, symbol: str, new_source: str) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Replace a whole definition (function, method, class) or a module or class level variable. You pass only the code; the system indents it (it does not format) and checks it.

        Use it to rewrite a definition completely. For a change of a few lines inside a definition use replace_in_symbol, to add code next to a definition add_code, to
        rename rename_symbol. The name in `new_source` must be the one of `symbol`.

        Args:
            path: the Python file, relative to the project
            symbol: the definition, as `name`, `Class.method` or `Class/method` (`name#2` for the second definition of one name)
            new_source: the complete new definition (decorators included); no placeholder comments

        """
        rel = self._python_file(path, "replace_symbol")
        before = self.files.read(rel)
        return self._run_plan(
            rel,
            before,
            self._plan_replace_symbol(rel, before, symbol, new_source),
        )

    def _plan_replace_variable(
        self,
        rel: str,
        before: str,
        symbol: str,
        new_source: str,
    ) -> Plan | str | None:
        """Plan the replacement of a module or class level variable (`x = 1`, `x: int = 1`, `a, b = …`, `type X = …`) by `new_source`, or return None when `symbol` is no variable; the new code must bind the same name."""
        node = find_variable(ast.parse(before), parts_of(symbol))
        if node is None:
            return None
        wanted = symbol.rsplit(".", 1)[-1].split("#", maxsplit=1)[0]
        try:
            bound = [
                n
                for stmt in ast.parse(new_source.strip()).body
                for n in bound_names(stmt)
            ]
        except SyntaxError:
            bound = [wanted]  # the gate names the syntax error
        if wanted not in bound:
            return (
                f"new_source binds {', '.join(bound) or 'no name'}, but the variable {symbol} is to be replaced: "
                f"name or symbol do not match. {NOTHING_WRITTEN_TEXT} To rename use rename_symbol."
            )
        start, end = node_span(node)
        text, formatted, problem = self._prepare(new_source, node.col_offset)
        lines = source_lines(before)
        after = "\n".join([*lines[: start - 1], *source_lines(text), *lines[end:]]) + (
            "\n" if before.endswith("\n") else ""
        )
        return Plan(after, ("container", parent_unit(symbol)), {}, problem, formatted)

    def _plan_replace_symbol(
        self,
        rel: str,
        before: str,
        symbol: str,
        new_source: str,
    ) -> Plan | str:
        """Plan the replacement of one definition in the text `before`: the new text and what the gate must hold to, or the refusal."""
        symbol = ".".join(parts_of(symbol))
        tree = ast.parse(before)
        node = find_definition(tree, parts_of(symbol))
        if node is None:
            variable = self._plan_replace_variable(rel, before, symbol, new_source)
            if variable is not None:
                return variable
            return NOT_FOUND.format(symbol=symbol, rel=rel)
        start, end = node_span(node)
        if node.col_offset and self._tab_indented(
            source_lines(before), start - 1, "at"
        ):
            return self._tab_refusal(rel)
        text, formatted, problem = self._prepare(new_source, node.col_offset)
        lines = source_lines(before)
        after = "\n".join([*lines[: start - 1], *source_lines(text), *lines[end:]]) + (
            "\n" if before.endswith("\n") else ""
        )
        wanted = re.sub(
            r"#1$", "", ".".join(parts_of(symbol))
        )  # `name#1` is the unit `name`
        plain = re.sub(r"#\d+$", "", wanted)
        parent = ".".join(parts_of(symbol)[:-1])
        intended = {
            (".".join([*parts_of(parent), name]) if parent else name): head
            for name, head in intended_heads(text).items()
        }
        if (
            plain != wanted and plain in intended
        ):  # the ordinal of a name that is defined twice stays on the key
            intended = {
                **{qual: head for qual, head in intended.items() if qual != plain},
                wanted: intended[plain],
            }
        if intended and wanted not in intended:
            return (
                f"new_source contains {', '.join(intended)}, but {wanted} is to be replaced: "
                f"name or symbol do not match. {NOTHING_WRITTEN_TEXT} To rename use rename_symbol."
            )
        # definitions the file does not have yet, beside the replaced one (same parent): the call means them too
        siblings = [
            qual
            for qual in intended
            if qual != wanted
            and parent_unit(qual) == parent_unit(wanted)
            and find_definition(tree, parts_of(qual)) is None
        ]
        anchor = (
            ("subtrees", "\n".join([wanted, *siblings]))
            if siblings
            else ("subtree", wanted)
        )
        return Plan(after, anchor, intended, problem, formatted)

    # -- add_code
    def add_code(
        self,
        path: str,
        new_source: str,
        symbol: str = "",
        where: str = "after",
    ) -> str:
        """Change Python files only with the write tools, not an editor or shell: only they check. Insert new code. With `symbol`: `before` or `after` put it next to the definition, `start` at the beginning of its body (a field), `end` at the end of its body (a method). Without `symbol`: `start` is the import block, otherwise the end of the file.

        Use it for a new function, method, field or import. A definition that already exists is refused: change it with replace_symbol. The system indents the code (it does not format) and
        checks it.

        Args:
            path: the Python file, relative to the project (a file that does not exist is created)
            new_source: the code to insert
            symbol: the definition the place refers to, as `name`, `Class.method` or `Class/method`; empty for the file as a whole
            where: before, after, start or end

        """
        rel = self._python_file(path, "add_code")
        before = self.files.read(rel) if self.files.exists(rel) else ""
        return self._run_plan(
            rel,
            before,
            self._plan_add_code(rel, before, new_source, symbol, where),
        )

    @staticmethod
    def _spot_beside(
        node: Definition | ast.stmt,
        lines: list[str],
        where: str,
        symbol: str,
    ) -> Spot | str:
        """Return the place for code before or after a definition or variable, or inside the body of a definition (`start`, `end`); the refusal when a variable is given a body place."""
        is_variable = not isinstance(node, DEFINITIONS)
        first_line, end = node_span(node)
        indent = node.col_offset
        if where == "before":
            return Spot(
                indent,
                0,
                comment_block_start(lines, first_line - 1, indent),
                2 if indent == 0 else 1,
                is_variable,
            )
        if where == "after":
            return Spot(indent, 2 if indent == 0 else 1, end, 0, is_variable)
        if not isinstance(node, DEFINITIONS):
            return f"{symbol} is a variable without a body: use where=before or after. {NOTHING_WRITTEN_TEXT}"
        if where == "start":
            return Writing._spot_at_start(node, lines)
        first = node.body[0]
        has_nested = any(isinstance(n, DEFINITIONS) for n in node.body)
        return Spot(first.col_offset, 1 if has_nested else 0, end)

    @staticmethod
    def _spot_at_start(node: Definition, lines: list[str]) -> Spot:
        """Return the place at the start of the body of a definition: in front of the first statement behind the docstring (next to the fields that are there, with a blank line before a definition), or behind the docstring when that is all there is."""
        first = node.body[0]
        has_doc = (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        )
        if not has_doc:
            return Spot(first.col_offset, 0, first.lineno - 1)
        rest = node.body[1:]
        if not rest:
            return Spot(first.col_offset, 1, first.end_lineno or first.lineno)
        begin = comment_block_start(lines, node_span(rest[0])[0] - 1, first.col_offset)
        return Spot(
            first.col_offset,
            0,
            begin,
            1 if isinstance(rest[0], DEFINITIONS) else 0,
        )

    @staticmethod
    def _spot_in_file(
        before: str, lines: list[str], where: str, *, future: bool = False
    ) -> Spot:
        """Return the place for code without a symbol: below the import block (`start`) or at the end of the file."""
        if where != "start":
            return Spot(0, -1, len(lines))  # the gap depends on the text
        # new imports: below the last import of the block at the top of the file
        tree = ast.parse(before)
        index, has_imports, has_docstring = import_block_position(tree, lines)
        if future:  # `from __future__` stands above the other imports
            index, has_imports = future_position(tree, lines)
            has_docstring = has_docstring or index > 0
        gap = 0 if has_imports or not (has_docstring or index) else 1
        blank_below = len(lines[index:]) - len(
            source_lines("\n".join(lines[index:]).lstrip("\n")),
        )
        tail = 0 if has_imports or index >= len(lines) else max(0, 1 - blank_below)
        return Spot(0, gap, index, tail)

    def _plan_imports(
        self, rel: str, before: str, new_source: str
    ) -> Plan | str | None:
        """Plan new imports (a `new_source` of imports only, whatever `where` says) into the import block, without the ones the file holds; None for other code."""
        found = import_only(new_source)
        if found is None:
            return None
        tree = ast.parse(before)
        fresh = missing_imports(tree, found)
        if not fresh:
            return f"Everything in new_source is already imported in {rel}. {NOTHING_WRITTEN_TEXT}"
        future = all(
            isinstance(n, ast.ImportFrom) and n.module == "__future__" for n in found
        )
        lines = source_lines(before)
        spot = self._spot_in_file(before, lines, "start", future=future)
        text, formatted, problem = self._prepare(fresh, 0)
        after_lines = [
            *lines[: spot.index],
            *([""] * spot.gap if lines else []),
            *source_lines(text),
            *([""] * spot.tail),
            *lines[spot.index :],
        ]
        return Plan(
            "\n".join(after_lines) + "\n",
            ("container", "<module>"),
            {},
            problem,
            formatted,
        )

    def _find_spot(
        self, rel: str, before: str, lines: list[str], symbol: str, where: str
    ) -> Spot | str:
        """Return the place for new code next to `symbol` (or in the file as a whole), or the refusal."""
        if not symbol:
            return self._spot_in_file(before, lines, where)
        tree = ast.parse(before)
        node = find_definition(tree, parts_of(symbol)) or find_variable(
            tree,
            parts_of(symbol),
        )
        if node is None:
            return NOT_FOUND.format(symbol=symbol, rel=rel)
        return self._spot_beside(node, lines, where, symbol)

    @staticmethod
    def _taken_names(rel: str, before: str, heads: dict[str, str]) -> str:
        """Return the refusal when a definition the new code holds exists already, else an empty text."""
        if not (before and heads):
            return ""
        tree = ast.parse(before)
        taken = [name for name in heads if find_definition(tree, parts_of(name))]
        if not taken:
            return ""
        return (
            f"{', '.join(taken)} already exists in {rel}. {NOTHING_WRITTEN_TEXT} "
            "To change it use replace_symbol, otherwise choose another name."
        )

    def _plan_add_code(
        self,
        rel: str,
        before: str,
        new_source: str,
        symbol: str,
        where: str,
    ) -> Plan | str:
        """Plan the insertion of code into the text `before`."""
        symbol = ".".join(parts_of(symbol))
        if where not in WHERE_VALUES:
            return f"where must be 'before', 'after', 'start' or 'end'. {NOTHING_WRITTEN_TEXT}"
        lines = source_lines(before)
        if not symbol:
            planned = self._plan_imports(rel, before, new_source)
            if planned is not None:
                return planned
        spot = self._find_spot(rel, before, lines, symbol, where)
        if isinstance(spot, str):
            return spot
        if spot.indent and self._tab_indented(lines, spot.index, where):
            return self._tab_refusal(rel)
        text, formatted, problem = self._prepare(new_source, spot.indent)
        gap, tail = spot.gap, spot.tail
        if gap < 0:
            # at the end of the file: two blank lines around a definition, none between statements
            last = ast.parse(before).body[-1] if lines else None
            gap = 2 if intended_heads(text) or isinstance(last, DEFINITIONS) else 0
        if spot.is_variable and not intended_heads(text):
            gap, tail = 0, 0  # a statement next to a variable: no blank lines
        after_lines = [
            *lines[: spot.index],
            *([""] * gap if lines else []),
            *source_lines(text),
            *([""] * tail),
            *lines[spot.index :],
        ]
        container = (
            (symbol if where in {"start", "end"} else parent_unit(symbol))
            if symbol
            else "<module>"
        )
        heads = intended_heads(text, container)
        taken = self._taken_names(rel, before, heads)
        if taken:
            return taken
        return Plan(
            "\n".join(after_lines) + "\n",
            ("container", container),
            heads,
            problem,
            formatted,
        )

    # -- replace_in_symbol
    def replace_in_symbol(
        self,
        path: str,
        symbol: str,
        old_string: str,
        new_string: str,
        mode: str = "literal",
        allow_multiple: bool = False,
    ) -> str:
        r"""Replace a piece of text (exactly once) inside one definition or variable. Nothing outside the definition can change.

        Use it for a small change in a long definition; `old_string` must occur exactly once in it (more context makes it unique), or set `allow_multiple` to replace every occurrence, or use `mode="regex"`. Layout
        differences (spaces, line breaks, commas) are tolerated when the text is otherwise unique; the answer says so.

        Args:
            path: the Python file, relative to the project
            symbol: the definition, as `name`, `Class.method` or `Class/method`
            old_string: the text to replace (a pattern with `mode="regex"`)
            new_string: the new text (`\1` may stand for a group with `mode="regex"`)
            mode: literal or regex (old_string is a pattern, new_string may contain \1)
            allow_multiple: replace every place the text occurs (or every match with regex), not only a single one

        """
        rel = self._python_file(path, "replace_in_symbol")
        before = self.files.read(rel)
        return self._run_plan(
            rel,
            before,
            self._plan_replace_in_symbol(
                rel,
                before,
                symbol,
                old_string,
                new_string,
                mode,
                allow_multiple,
            ),
        )

    @staticmethod
    def _literal_in_segment(
        segment: str,
        start: int,
        symbol: str,
        texts: tuple[str, str],
        *,
        allow_multiple: bool,
    ) -> tuple[list[str], str] | str:
        """Replace the text `texts[0]` by `texts[1]` in the lines of a definition (`start` is its first line): return the new lines and a note, or the refusal. The text has to occur once, every occurrence is replaced with `allow_multiple`; a text that matches only after the layout is aligned is taken when it is unambiguous."""
        old_string, new_string = texts
        count = segment.count(old_string) if old_string else 0
        if count == 0:
            spans = tolerant_matches(segment, old_string) if old_string.strip() else []
            if len(spans) > 1:
                return f"old_string matches {len(spans)} places in {symbol} after the layout is aligned. {NOTHING_WRITTEN_TEXT} Name exactly one place (more context)."
            if not spans:
                return (
                    f"old_string does not occur in {symbol}. {NOTHING_WRITTEN_TEXT}"
                    + missing_text_hint(segment, old_string)
                )
            first, last = spans[0]
            line = start + segment.count("\n", 0, first)
            note = f"Note: old_string matched only after the layout was aligned (spaces, line breaks, commas); the place from line {line} was replaced."
            return (segment[:first] + new_string + segment[last:]).split("\n"), note
        if count == 1:
            return segment.replace(old_string, new_string, 1).split("\n"), ""
        if not allow_multiple:
            return f"old_string occurs {count} times in {symbol}. {NOTHING_WRITTEN_TEXT} Name exactly one place (more context), or set allow_multiple=true to replace all {count}."
        lines = [
            start + segment.count("\n", 0, at)
            for at in occurrences(segment, old_string)
        ]
        note = (
            f"{count} places replaced (line {', '.join(str(n) for n in lines[:10])})."
        )
        return segment.replace(old_string, new_string).split("\n"), note

    def _plan_replace_in_symbol(
        self,
        rel: str,
        before: str,
        symbol: str,
        old_string: str,
        new_string: str,
        mode: str = "literal",
        allow_multiple: bool = False,
    ) -> Plan | str:
        """Plan the replacement of a text inside one definition of the text `before`; `mode="regex"` takes `old_string` as a pattern."""
        symbol = ".".join(parts_of(symbol))
        if mode == "literal" and old_string.endswith("\n") and new_string:
            # the text of whole lines is replaced by whole lines: without the final line break the next line would be glued to the new text
            new_string = new_string.removesuffix("\n") + "\n"
        tree = ast.parse(before)
        node = find_definition(tree, parts_of(symbol)) or find_variable(
            tree,
            parts_of(symbol),
        )
        if node is None:
            return NOT_FOUND.format(symbol=symbol, rel=rel)
        start, end = node_span(node)
        lines = source_lines(before)
        segment = "\n".join(lines[start - 1 : end])
        note = ""
        try:
            by_regex = check_mode(mode) == "regex"
            if by_regex:
                found = regex_matches(
                    segment,
                    old_string,
                    symbol,
                    allow_multiple=allow_multiple,
                )
                first_lines = [start + n - 1 for n in match_lines(segment, found)]
                segment = regex_replace(segment, found, expand_all(found, new_string))
                note = f"{len(found)} places replaced (line {', '.join(str(n) for n in first_lines[:10])})."
        except RegexError as error:
            return str(error)
        if by_regex:
            replaced = segment.split("\n")
        else:
            done = self._literal_in_segment(
                segment,
                start,
                symbol,
                (old_string, new_string),
                allow_multiple=allow_multiple,
            )
            if isinstance(done, str):
                return done
            replaced, note = done
        after = "\n".join([*lines[: start - 1], *replaced, *lines[end:]]) + (
            "\n" if before.endswith("\n") else ""
        )
        expect = (
            ("subtree", re.sub(r"#1$", "", symbol))
            if isinstance(node, DEFINITIONS)
            else ("container", parent_unit(symbol))
        )
        return Plan(after, expect, note=note)
