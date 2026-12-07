# Copyright 2026 Manfred Kaiser. Released under the MIT license.
# ruff: noqa: FBT001, FBT002, PLR0913, PLR0917
# pylint: disable=too-many-arguments,too-many-positional-arguments
"""The read tools: `code_read`, `code_find`, `code_grep` and `code_check`.

Each tool answers a question that the toolbox answers with several methods (an outline, a definition, a file, the uses of a name, the type of a name, a library): one `target` selects the thing, `view` the way to look at it. The methods of the toolbox stay as they are and do the work; this class only chooses which one to call and passes the arguments on under the names of the one vocabulary (`fachwerk_mcp.code.selector` reads the target).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from fachwerk_mcp.code.responses import next_targets
from fachwerk_mcp.code.toolbox.helpers import ToolError, clip
from fachwerk_mcp.code.toolbox.targets import (
    FILE,
    FOLDER,
    LINES,
    PACKAGE,
    PROJECT,
    SYMBOL,
)

if TYPE_CHECKING:
    from fachwerk_mcp.code.toolbox import Toolbox
    from fachwerk_mcp.code.toolbox.targets import Resolved

#: the views of `code_read`
VIEWS: Final = ("auto", "outline", "source", "overview", "refs", "impls", "def", "type")
#: the regions of `code_grep`
REGIONS: Final = ("all", "code", "strings", "sql")
#: matches `code_find` shows when `limit` is 0
FIND_LIMIT: Final = 30
PYTHON_SUFFIXES: Final = (".py", ".pyi")


class ReadSurface:
    """The read tools: every public method is a tool of the same name."""

    def __init__(self, box: Toolbox) -> None:
        """Take the toolbox of the project that does the work."""
        self.box = box

    def read(
        self,
        target: str = "",
        view: str = "auto",
        depth: int = -1,
        precise: bool = False,
        offset: int = 0,
        limit: int = 0,
        context: int = 0,
        max_chars: int = 0,
    ) -> str:
        """Read code when you know the name or the path: a definition, a file, an outline, the uses of a name, a library; no target: the project overview.

        Args:
            target: `path`, `path:Class.method`, `path:10-40`, a name, `pkg:requests.api`; empty: the project overview
            view: auto (definition: source; Python file or folder: outline), outline, source, overview, refs (uses), impls (subclasses), def, type (language server)
            depth: levels below the top one in an outline
            precise: refs by the language server (exact, slower)
            offset: first line of a file or library (negative: from the end)
            limit: lines to read
            context: lines around a definition
            max_chars: cut the answer after this many characters

        """
        found = self.box.resolve_target(target)
        chosen = self._view(view, found)
        if chosen == "overview":
            return self.box.project_overview()
        if chosen == "outline":
            return self._outline(found, depth, max_chars)
        if chosen == "source":
            return self._source(found, offset, limit, context, max_chars)
        if chosen == "refs":
            return self._refs(found, precise=precise, max_chars=max_chars)
        if chosen == "impls":
            return self.box.find_implementations(
                self._name_of(found, chosen), max_chars
            )
        return self._language_server(found, chosen)

    def find(
        self,
        query: str,
        kind: str = "",
        scope: str = "",
        exact: bool = False,
        depth: int = -1,
        limit: int = 0,
        max_chars: int = 0,
    ) -> str:
        """Find definitions and variables when you know only part of the name or the kind: `Class/method` (end of the path), `/Class/method` (whole path), `name#2` (the second of that name).

        Every match is one line with its path and line; read it with `code_read`.

        Args:
            query: a name, a part of a name or a path of names
            kind: class, function, method, variable or type (comma for several, `!` excludes)
            scope: a file or folder to search in; empty: the whole project
            exact: the name must match whole, not as a part
            depth: show the members of a match down to this level (default: none)
            limit: matches to show (default 30)
            max_chars: cut the answer after this many characters

        """
        answer = self.box.find_symbol(
            query,
            kind=kind,
            depth=max(depth, 0),
            substring=not exact,
            max_matches=limit if limit > 0 else FIND_LIMIT,
            scope=scope,
        )
        return clip(answer, max_chars) if max_chars > 0 else answer

    def grep(
        self,
        query: str,
        scope: str = "",
        glob: str = "*.py",
        region: str = "all",
        context: int = 0,
        ignore_case: bool = False,
        multiline: bool = False,
        exclude: str = "",
        max_chars: int = 0,
    ) -> str:
        """Search text with a regular expression when you know only the text; the hits are grouped by the definition they are in.

        `glob` is a file name pattern such as `*.html`, or with a slash a path pattern such as `docs/*.md` (comma for several); `region` limits the search in Python files to the code (not comments and strings), to string literals, or to SQL text in strings.

        Args:
            query: a regular expression
            scope: a file or folder (comma for several); empty: the whole project
            glob: file name pattern, or a path pattern with a slash
            region: all, code, strings or sql
            context: lines before and after a hit
            ignore_case: ignore case
            multiline: the pattern may span line breaks (`.` matches them too)
            exclude: file pattern to leave out
            max_chars: cut the answer after this many characters

        """
        chosen = region.strip().lower() or "all"
        if chosen not in REGIONS:
            msg = f"`region` is one of {', '.join(REGIONS)}, not {region!r}."
            raise ToolError(msg)
        where = scope.strip() or "."
        if chosen in {"strings", "sql"}:
            return self.box.find_strings(
                pattern=query, sql=chosen == "sql", path="" if where == "." else where
            )
        return self.box.grep(
            query,
            path=where,
            glob=glob,
            context=context,
            ignore_case=ignore_case,
            exclude_glob=exclude,
            multiline=multiline,
            only_code=chosen == "code",
            max_chars=max_chars,
        )

    def check(
        self,
        target: str = "",
        changed: bool = False,
        all_findings: bool = False,
        severity: str = "",
        references: bool = False,
        max_chars: int = 0,
    ) -> str:
        """Check Python files without changing them: syntax, the fixed ruff rules and security rules; use it over everything you touched before you finish.

        Empty target (or `changed`): the files that changed or are new since the last commit, one line each. A file: its findings. With `severity` or `references`, or a definition as target, the type findings of the language server for that file, grouped by definition.

        Args:
            target: a Python file or definition (`path.py:Class.method`), or a folder with `changed`; empty: the changed files
            changed: check the files that changed since the last commit (in the folder of `target`, if given)
            all_findings: show every finding (default: the first ten and a count by rule)
            severity: lowest severity of the type findings to show (error, warning, information, hint)
            references: also show the places that use a name with a finding
            max_chars: cut the answer after this many characters

        """
        answer = self._checked(target, changed, all_findings, severity, references)
        return clip(answer, max_chars) if max_chars > 0 else answer

    def _checked(
        self,
        target: str,
        changed: bool,
        all_findings: bool,
        severity: str,
        references: bool,
    ) -> str:
        """Return the report of a check: the changed files, one file, or the type findings of the language server."""
        if not target.strip():
            return self.box.check_changed()
        found = self.box.resolve_target(target)
        if changed or found.kind in {FOLDER, PROJECT}:
            return self.box.check_changed(found.rel)
        if found.kind not in {FILE, SYMBOL, LINES}:
            msg = "A check takes a Python file or a definition."
            raise ToolError(msg)
        if found.kind == SYMBOL or severity or references:
            return self.box.lsp_diagnostics(
                found.rel,
                all_findings=all_findings,
                symbol=self._qualified(found) if found.kind == SYMBOL else "",
                min_severity=severity,
                references=references,
            )
        return self.box.check(found.rel, all_findings=all_findings)

    @staticmethod
    def _view(view: str, found: Resolved) -> str:
        """Return the view to use: the one asked for, or the natural one for the kind of target; refuse an unknown view."""
        chosen = view.strip().lower() or "auto"
        if chosen not in VIEWS:
            msg = f"`view` is one of {', '.join(VIEWS)}, not {view!r}."
            raise ToolError(msg)
        if chosen != "auto":
            return chosen
        if found.kind == PROJECT:
            return "overview"
        if found.kind == FOLDER or (
            found.kind == FILE and found.rel.endswith(PYTHON_SUFFIXES)
        ):
            return "outline"
        return "source"

    @staticmethod
    def _qualified(found: Resolved) -> str:
        """Return the name path of the first definition a target names."""
        return found.matches[0][1]["q"] if found.matches else ""

    def _outline(self, found: Resolved, depth: int, max_chars: int) -> str:
        """Return the outline of the file, the folder, the lines or the definitions a target names."""
        if found.kind == PROJECT:
            return self.box.project_overview()
        if found.kind == PACKAGE:
            return self.box.lsp_symbols(module=found.module)
        if found.kind == LINES:
            where = f"{found.rel}:{found.first}-{found.last or ''}".rstrip("-")
        elif found.kind == SYMBOL:
            where = ",".join(
                dict.fromkeys(f"{rel}:{sym['q']}" for rel, sym in found.matches)
            )
        else:
            where = found.rel
        return self.box.outline(where, depth, max_chars)

    def _source(
        self,
        found: Resolved,
        offset: int,
        limit: int,
        context: int,
        max_chars: int,
    ) -> str:
        """Return the source of what a target names."""
        if found.kind == SYMBOL:
            return self.box.read_symbol(
                ",".join(f"{rel}:{sym['l']}" for rel, sym in found.matches), context
            )
        if found.kind == LINES:
            span = found.last - found.first + 1 if found.last else limit
            return self.box.read_file(found.rel, found.first, span, max_chars)
        if found.kind == FILE:
            return self.box.read_file(found.rel, offset, limit, max_chars)
        if found.kind == PACKAGE:
            return self.box.read_library_source(
                found.module,
                symbol=".".join(found.parts),
                offset=offset,
                limit=limit,
                max_chars=max_chars,
            )
        if found.kind == PROJECT:
            return self.box.project_overview()
        msg = (
            f"{found.rel} is a folder and has no source; view=outline lists its files."
        )
        raise ToolError(msg)

    def _name_of(self, found: Resolved, view: str) -> str:
        """Return the name of the definition a view works on; refuse a target that is no definition."""
        if found.kind != SYMBOL:
            msg = f"view={view} needs a definition as target, for example `path.py:Class.method`."
            raise ToolError(msg)
        return f"{found.rel}:{self._qualified(found)}"

    def _refs(self, found: Resolved, *, precise: bool, max_chars: int) -> str:
        """Return the uses of a definition, by the index or (`precise`) by the language server; name the other definitions when the name is not unique."""
        name = self._name_of(found, "refs")
        if precise:
            answer = self.box.lsp_references(found.rel, symbol=self._qualified(found))
        else:
            answer = self.box.find_references(name, max_chars=max_chars)
        others = [f"{rel}:{sym['q']}" for rel, sym in found.matches[1:]]
        if others:
            answer += f"\nThe name has {len(found.matches)} definitions, these are the uses of {name}. {next_targets(others)}"
        return answer

    def _language_server(self, found: Resolved, view: str) -> str:
        """Return the definition (`def`) or the signature (`type`) of a name by the language server."""
        if found.kind == SYMBOL:
            path, line, symbol = found.rel, 0, self._qualified(found)
        elif found.kind == LINES:
            path, line, symbol = found.rel, found.first, ""
        else:
            msg = f"view={view} needs a definition or a line as target, for example `path.py:Class.method` or `path.py:42`."
            raise ToolError(msg)
        if view == "def":
            return self.box.lsp_definition(path, line, symbol)
        return self.box.lsp_hover(path, line, symbol)


#: the tools of this class by their short name
READ_SURFACE_TOOLS: Final = ("read", "find", "grep", "check")
