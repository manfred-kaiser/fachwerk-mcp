# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# ruff: noqa: FBT001, FBT002
# The tool parameters (`ignore_case`, `multiline`, `only_code`, `sql`) are part of the tool schema and are passed by name by the SDK.
"""Search and read tools of the toolbox: `grep`, `read_file` and `find_strings`.

`grep` searches files with a regular expression and groups the hits by the definition they are in; `read_file` reads lines of a file (a long Python file gives its outline
first); `find_strings` searches only string literals, or the SQL strings and query calls of the index. All of them leave out files that git ignores and files that look
like secrets.
"""

from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING

from fachwerk_mcp.code.adapter_base import PYTHON_SUFFIXES
from fachwerk_mcp.code.grep import (
    FileHits,
    find_hits,
    glob_matches,
    graded,
    split_globs,
)
from fachwerk_mcp.code.pyast import constant_docstrings
from fachwerk_mcp.code.search import source_lines
from fachwerk_mcp.code.toolbox.constants import (
    DEFINITION_LINE,
    LARGE_PY_LINES,
    MAX_NAMES,
    NOISY_FILE,
    NOISY_LINES,
    READ_LINES,
)
from fachwerk_mcp.code.toolbox.git_tools import GIT_FAILED
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    clip,
    is_test_path,
    output_limit,
)
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

if TYPE_CHECKING:
    from fachwerk_mcp.code.index import Record

#: the most strings `find_strings` lists
STRINGS_SHOWN = 40
#: the longest piece of a string or source line `find_strings` shows
STRING_CHARS = 130
SQL_CHARS = 110
#: the lines of the module head `read_file` shows with the outline of a long Python file
HEAD_LINES = 40

NOISY_NOTE = (
    f"[This looks like a changelog, license, configuration, lock or generated file: at most {NOISY_LINES} lines per call. "
    "project_overview already summarises style and check commands; use grep to find the entry.]"
)
INVALID_PATTERN = "The search pattern is invalid: {error}. Correct the pattern (protect special characters like ( or [ with a backslash) or search for plain text."

#: a row of `find_strings`: (is a test file, file, line, text)
type StringRow = tuple[bool, str, int, str]


def _numbered_rows(chunk: list[str], first: int, budget: int) -> list[str]:
    """Return the lines of a chunk as `number: text`, as many as fit in `budget` characters (the first line always, cut when it is longer)."""
    rows: list[str] = []
    used = 0
    for number, line in enumerate(chunk, start=first):
        row = f"{number}: {line}"
        if used + len(row) + 1 > budget and rows:
            break
        if len(row) > budget:
            row = row[:budget] + f"… [+{len(row) - budget} characters]"
        rows.append(row)
        used += len(row) + 1
    return rows


def compile_pattern(pattern: str, flags: int = 0) -> re.Pattern[str]:
    """Compile a search pattern; `ToolError` with advice when it is not a valid regular expression."""
    try:
        return re.compile(pattern, flags)
    except re.error as error:
        raise ToolError(INVALID_PATTERN.format(error=error)) from None


class SearchTools(ToolboxSurface):
    """Search and read tools: grep, read_file, find_strings."""

    def _unignored(self) -> set[str] | None:
        """Return the files git does not ignore (tracked and untracked, relative to the root), or None when the project is no git repository."""
        listed = self.git(["ls-files", "-co", "--exclude-standard", "-z"])
        if listed.startswith(GIT_FAILED):
            return None
        return {name for name in listed.split("\0") if name}

    def _search_files(self, starts: list[str], glob: str, exclude: str) -> list[str]:
        """Return the files below the starting points that match `glob` (several with comma), not `exclude`, and are not ignored by git."""
        patterns = split_globs(glob) or ["*"]
        excluded = split_globs(exclude)
        allowed = self._unignored()
        found: list[str] = []
        seen: set[str] = set()
        for start in starts:
            for rel in self.files.walk(
                start,
                patterns[0] if len(patterns) == 1 else "*",
            ):
                if rel in seen or self.files.is_secret(rel):
                    continue
                seen.add(rel)
                if len(patterns) > 1 and not glob_matches(rel, patterns):
                    continue
                if excluded and glob_matches(rel, excluded):
                    continue
                if allowed is not None and rel not in allowed:
                    continue
                found.append(rel)
        return found

    def grep(  # noqa: PLR0913, PLR0917  # pylint: disable=too-many-arguments,too-many-positional-arguments  # the parameters are the tool schema
        self,
        pattern: str,
        path: str = ".",
        glob: str = "*.py",
        context: int = 0,
        ignore_case: bool = False,
        exclude_glob: str = "",
        before: int = -1,
        after: int = -1,
        multiline: bool = False,
        only_code: bool = False,
        max_chars: int = 0,
    ) -> str:
        """Search with a regular expression; the hits are grouped by the definition they are in, files that git ignores are left out. Several paths with a comma.

        `glob` is a file name pattern such as `*.html` (comma for several); `exclude_glob` leaves files out; `context` is the number of lines before and after a hit (`before` and `after` set them apart); `multiline` lets the pattern span line breaks (`.` matches them too); `only_code` searches only Python code, not comments and strings.
        """
        flags = (re.IGNORECASE if ignore_case else 0) | (
            re.MULTILINE | re.DOTALL if multiline else 0
        )
        regex = compile_pattern(pattern, flags)
        starts = [
            self.files.rel(part)
            for part in re.split(r"\s*,\s*", path.strip() or ".")
            if part
        ][:MAX_NAMES] or ["."]
        missing = [
            start
            for start in starts
            if not self.files.exists(start) and not self.files.is_dir(start)
        ]
        if missing:
            msg = "This path does not exist: " + ", ".join(missing) + "."
            raise ToolError(msg)
        found: dict[str, FileHits] = {}
        searched = 0
        for rel in self._search_files(
            starts,
            "*.py" if only_code and glob == "*" else glob,
            exclude_glob,
        ):
            if only_code and not rel.endswith(PYTHON_SUFFIXES):
                continue
            try:
                lines = source_lines(self.files.read(rel))
            except ToolError:
                continue
            searched += 1
            hits = find_hits(lines, regex, multiline=multiline, only_code=only_code)
            if hits:
                found[rel] = FileHits(lines, hits)
        if not found:
            where = ", ".join(starts)
            return f"No hits ({searched} files matching {glob} searched under {where})."

        def rank(rel: str) -> tuple[bool, bool, bool, str]:
            data = found[rel]
            has_definition = any(
                DEFINITION_LINE.match(data.lines[first - 1])
                for first, _last in data.hits
            )
            return (
                is_test_path(rel),
                "/migrations/" in "/" + rel,
                not has_definition,
                rel,
            )

        def symbols_of(rel: str) -> list[Record]:
            return self.index.refresh(rel)["symbols"] if rel.endswith(".py") else []

        return graded(
            found,
            sorted(found, key=rank),
            symbols_of,
            output_limit(max_chars),
            (context if before < 0 else before, context if after < 0 else after),
        )

    def read_file(
        self,
        path: str,
        offset: int = 0,
        limit: int = 0,
        max_chars: int = 0,
    ) -> str:
        """Read lines of a file (for Python, read_symbol is usually better); a negative `offset` counts from the end.

        `offset` is the first line (-50: the last 50 lines); `limit` is the number of lines.
        """
        rel = self.files.rel(path)
        if self.files.is_secret(rel):
            msg = "This file looks like a credentials file and is not read. Go on without it; the user gives values from it themselves."
            raise ToolError(msg)
        lines = source_lines(self.files.read(rel))
        if not lines:
            self.files.mark_seen(rel)
            return f"{rel} is empty (0 lines)."
        explicit = offset != 0 or limit > 0
        if rel.endswith(".py") and not explicit and len(lines) > LARGE_PY_LINES:
            return self._structure_instead(rel, lines)
        if offset > len(lines):
            msg = f"{rel} has only {len(lines)} lines; offset {offset} is past the end of the file. Read the last lines with offset=-50."
            raise ToolError(msg)
        if offset < 0:
            first = max(len(lines) + offset + 1, 1)
            limit = limit or -offset
        else:
            first, limit = max(offset, 1), limit or READ_LINES
        noisy = NOISY_FILE.search(rel) is not None and len(lines) > NOISY_LINES
        if noisy:
            limit = min(limit, NOISY_LINES)
        chunk = lines[first - 1 : first - 1 + limit]
        rows = _numbered_rows(chunk, first, output_limit(max_chars))
        last = first + len(rows) - 1
        notes: list[str] = []
        if last < len(lines):
            why = (
                " (character limit, max_chars raises it)"
                if len(rows) < len(chunk)
                else ""
            )
            notes.append(
                f"[{len(lines)} lines in total, the output ends at line {last}{why}; continue with offset={last + 1}]",
            )
        elif limit > len(chunk) and offset >= 0 and explicit:
            notes.append(f"[The file has only {len(lines)} lines; shown to the end]")
        if noisy:
            notes.append(NOISY_NOTE)
        result = "\n".join(rows) + "".join(f"\n{note}" for note in notes)
        self.count_read(rel, result)
        self.files.mark_seen(rel)
        return result

    def _structure_instead(self, rel: str, lines: list[str]) -> str:
        """Return the module head and the outline of a long Python file that was read without a range (the whole file would flood the answer)."""
        record = self.index.refresh(rel)
        first_def = min((s["l"] for s in record["symbols"]), default=len(lines) + 1)
        head = "\n".join(
            f"{n}: {line}"
            for n, line in enumerate(lines[: min(first_def - 1, HEAD_LINES)], start=1)
        )
        answer = clip(
            f"{rel} has {len(lines)} lines, so only the structure.\nModule head:\n{head}\n\n{self.file_outline(rel)}\n"
            "[read_symbol reads one definition (also 'path:line' for a grep hit), read_file with offset and limit a range of lines.]",
        )
        self.count_read(rel, answer)
        return answer

    def find_strings(self, pattern: str = "", sql: bool = False, path: str = "") -> str:
        """Search only in string literals; with `sql` true: SQL strings and database query calls."""
        prefix = self.files.rel(path) if path else ""
        prefix = "" if prefix == "." else prefix
        regex = compile_pattern(pattern, re.IGNORECASE) if pattern else None
        if regex is None and not sql:
            return "Give a pattern or use sql=true."
        rows: list[StringRow] = []
        for rel in sorted(self.index.files):
            if (prefix and not rel.startswith(prefix)) or "/migrations/" in "/" + rel:
                continue
            record = self.index.files[rel]
            test = is_test_path(rel)
            try:
                text = self.files.read(rel)
            except ToolError:
                continue
            if sql:
                rows.extend(self._sql_rows(rel, test, record, text, regex))
            elif regex is not None and regex.search(text):
                rows.extend(_string_rows(rel, test, text, regex))
        if not rows:
            return (
                "No matching strings."
                if not sql
                else "No SQL strings or query calls found."
            )
        rows.sort(key=lambda row: (row[0], row[1], row[2]))
        out = [f"{len(rows)} hits"]
        out += [
            f"{rel}:{line} in {self.owner_of(rel, line)}: {text}"
            for _, rel, line, text in rows[:STRINGS_SHOWN]
        ]
        if len(rows) > STRINGS_SHOWN:
            out.append(
                f"[{len(rows) - STRINGS_SHOWN} more, narrow down with path or pattern]",
            )
        return clip("\n".join(out))

    @staticmethod
    def _sql_rows(
        rel: str,
        test: bool,
        record: Record,
        text: str,
        regex: re.Pattern[str] | None,
    ) -> list[StringRow]:
        """Return the SQL strings and the query calls (`.filter()`, `.execute()` ...) the index found in one file, optionally only those that match the pattern."""
        rows: list[StringRow] = [
            (test, rel, number, f"SQL: {sql_text[:SQL_CHARS]}")
            for number, sql_text in record["sql"]
            if not regex or regex.search(sql_text)
        ]
        lines = text.splitlines()
        for number, attr in record["orm"]:
            source = lines[number - 1].strip() if 0 < number <= len(lines) else ""
            if not regex or regex.search(source):
                rows.append(
                    (test, rel, number, f"Query .{attr}(): {source[:SQL_CHARS]}"),
                )
        return rows


def _string_rows(
    rel: str,
    test: bool,
    text: str,
    regex: re.Pattern[str],
) -> list[StringRow]:
    """Return the string literals of one file (without docstrings) in which the pattern matches: the first matching line of each."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    docstrings = constant_docstrings(tree)
    rows: list[StringRow] = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str | bytes)
            and id(node) not in docstrings
        ):
            continue
        # bytes literals count too (protocol markers like b"]]>]]>")
        is_bytes = isinstance(node.value, bytes)
        value = (
            node.value.decode("utf-8", "backslashreplace")
            if isinstance(node.value, bytes)
            else node.value
        )
        match = regex.search(value)
        if match:
            offset = value[: match.start()].count("\n")
            value_lines = value.splitlines()
            shown = (
                value_lines[offset][:STRING_CHARS]
                if value_lines
                else value[:STRING_CHARS]
            )
            rows.append(
                (
                    test,
                    rel,
                    node.lineno + offset,
                    ("Bytes: " if is_bytes else "") + shown,
                )
            )
    return rows
