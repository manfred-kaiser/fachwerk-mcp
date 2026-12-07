# Copyright 2026 Manfred Kaiser. Released under the MIT license.
# ruff: noqa: FBT001, FBT002
# The booleans are parameters of the tools (their schema), not an invitation to call them positionally.
"""The language-server tools: `lsp_definition`, `lsp_references`, `lsp_hover`, `lsp_symbols`, `lsp_diagnostics` and `restart_language_server`.

The tools ask `ty` (role `types`) through the operations of `fachwerk_mcp.lsp.operations`; positions are 1-based lines and columns in characters, the language-server
layer converts them to what the server counts. A server that is not installed, crashed or was switched off after crashing never produces an empty result that
looks like "nothing found": the answer says `language-server checks unavailable: <reason>` and names the tool that works without a server.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from fachwerk_mcp.code.gate_verdict import SHOWN_FINDINGS
from fachwerk_mcp.code.libs import (
    LINE_CHARS,
    MAX_PLACES,
    count_text,
    group_report,
    known_severity,
    library_symbols,
    module_file,
    name_line,
    outside_places,
    places_text,
    position_at,
    regex_spot,
    server_state,
    severity_rank,
    site_dirs,
)
from fachwerk_mcp.code.search import parse_span, source_lines
from fachwerk_mcp.code.symcache import SymbolCache
from fachwerk_mcp.code.toolbox.constants import LSP_NEIGHBOURS
from fachwerk_mcp.code.toolbox.helpers import ToolError, clip
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface
from fachwerk_mcp.lsp.adapters import to_findings
from fachwerk_mcp.lsp.client import LspUnavailableError
from fachwerk_mcp.lsp.hub import ROLE_LINT, ROLE_TYPES
from fachwerk_mcp.lsp.models import Answer, Diagnostic, Location, Symbol
from fachwerk_mcp.lsp.positions import locate

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from fachwerk_mcp.code.findings import Finding
    from fachwerk_mcp.lsp.hub import LspHub
    from fachwerk_mcp.lsp.models import Position
    from fachwerk_mcp.lsp.operations import Operations

#: what the answer suggests when the server cannot answer: the tool that needs no language server
INSTEAD_DEFINITION = "Use code_find, code_read or code_grep to find the definition."
INSTEAD_REFERENCES = (
    "Use code_read with view=refs (it needs no language server) or code_grep."
)
INSTEAD_HOVER = "Use code_read to see the signature."
INSTEAD_SYMBOLS = "Use code_read (one file) or code_find (the project)."
INSTEAD_DIAGNOSTICS = (
    "Use code_check without severity, which runs the other checks of the write gate."
)
RESTART_HINT = "`fachwerk` with the topic `servers` and `restart` starts it again."
#: the answer of a tool that asked the server a question about one place
LSP_NO_SERVER = "language-server checks unavailable: no language server is set up for this project. Use code_read with view=refs, code_find and code_grep instead."
#: how many places `lsp_symbols` lists for a search in the project
MAX_SYMBOLS = 30
#: the servers `restart_language_server` knows by name
SERVER_ROLES = {
    "python": ROLE_TYPES,
    "ty": ROLE_TYPES,
    ROLE_TYPES: ROLE_TYPES,
    "ruff": ROLE_LINT,
    ROLE_LINT: ROLE_LINT,
}
SERVER_LABELS = {ROLE_TYPES: "ty", ROLE_LINT: "ruff"}
#: the limit of findings shown when `all_findings` is set
ALL_FINDINGS = 10_000
HOVER_LIMIT = 3000
#: the most places `lsp_references` lists when asked for more
MAX_LIMIT = 200


class LspTools(ToolboxSurface):
    """The tools that ask the language server of the project."""

    def _hub(self) -> LspHub:
        """Return the language servers of the project (the tools that need them are offered only when a server is usable); `ToolError` when there is none."""
        if self.lsp is None:
            raise ToolError(LSP_NO_SERVER)
        return self.lsp

    # -- plumbing ------------------------------------------------------------------

    def _ask[T](
        self,
        call: Callable[[Operations], Answer[T]],
        empty: Callable[[], T],
    ) -> Answer[T]:
        """Run an operation on the type server of the project; a server that cannot be reached is an answer that says so, a call that is wrong in itself a `ToolError`."""
        try:
            return call(self._hub().operations(self.root, ROLE_TYPES))
        except LspUnavailableError as exc:
            return Answer(
                empty(), exc.text(), degraded=exc.degraded, cause=str(exc.cause)
            )
        except ToolError:
            raise
        except ValueError as exc:
            raise ToolError(str(exc)) from None

    @staticmethod
    def _unavailable(answer: Answer[object], instead: str) -> str:
        """Return the text for a tool whose server could not answer: why, what to use instead, and how to start the server again when it was switched off."""
        reason = answer.unavailable.rstrip(". ")
        hint = f" {RESTART_HINT}" if answer.degraded else ""
        return f"{reason}. {instead}{hint}"

    def _refuse_protected(self, rel: str) -> None:
        """Refuse a protected file (secrets): the tools show lines of the files they ask about."""
        if self.files.is_secret(rel):
            msg = f"{rel} is a protected file (it may hold secrets); the tools do not read it."
            raise ToolError(msg)

    def _peek(self, rel: str) -> str | None:
        """Return the text of a file for display without touching the state of the write guard (a look at a file is not a read of the model); None when it is a protected file or cannot be read."""
        try:
            checked = self.files.rel(rel)
            if self.files.is_secret(checked):
                return None
            text = self.files.absolute(checked).read_text(encoding="utf-8")
        except (ToolError, OSError, UnicodeDecodeError):
            return None
        return text.removeprefix("\ufeff").replace("\r\n", "\n")

    def _lsp_target(
        self,
        path: str,
        line: int,
        symbol: str,
        pattern: str,
        tool: str,
    ) -> tuple[str, str, Position]:
        """Return `(file, text, position)` of the place to ask about: a line and a name on it, a regular expression with one group (its first match in the file), or a definition by name (`Class.method`, `path.py:name`)."""
        if line > 0 or pattern:
            if not path:
                msg = "Give path (the file to ask about) with line or pattern."
                raise ToolError(msg)
            rel = self._python_file(path, tool)
            self._refuse_protected(rel)
            text = self.files.read(rel)
            try:
                if line > 0:
                    return rel, text, locate(text, line, symbol, rel)
                number, column, name, _count = regex_spot(text, pattern)
            except ValueError as exc:
                raise ToolError(str(exc)) from None
            return rel, text, position_at(number, column, name)
        if not symbol:
            msg = "Give line (from 1) and symbol, or symbol as a name (Class.method), or pattern."
            raise ToolError(msg)
        rel, found = self.locate(f"{path}:{symbol}" if path else symbol)
        self._refuse_protected(rel)
        text = self.files.read(rel)
        number, column = name_line(
            source_lines(text),
            found["l"],
            found["e"],
            found["n"],
        )
        return rel, text, position_at(number, column, found["n"])

    def _source_line(self, rel: str, line: int, cache: dict[str, list[str]]) -> str:
        """Return one line of a file of the project, trimmed (empty when it is protected or unreadable)."""
        if rel not in cache:
            text = self._peek(rel)
            cache[rel] = source_lines(text) if text is not None else []
        rows = cache[rel]
        return rows[line - 1].strip()[:LINE_CHARS] if 0 < line <= len(rows) else ""

    def _place_lines(
        self, places: list[Location], limit: int = MAX_PLACES
    ) -> list[str]:
        """Return the places of the project as `path:line:column source` lines, at most `limit` (default `MAX_PLACES`), the rest counted."""
        cache: dict[str, list[str]] = {}
        rows = [
            f"{place.path}:{place.line}:{place.column} {self._source_line(place.path, place.line, cache)}".rstrip()
            for place in places[:limit]
        ]
        if len(places) > limit:
            rows.append(f"[{len(places) - limit} more]")
        return rows

    # -- navigation --------------------------------------------------------------------

    def lsp_definition(
        self,
        path: str = "",
        line: int = 0,
        symbol: str = "",
        pattern: str = "",
    ) -> str:
        """Find the definition of a name with the language server (follows imports and inheritance; a target in an installed package comes with its file and line).

        Use it when `find_symbol` and `grep` cannot tell which definition a name at a place means. Returns `path:line:column source` lines; places in installed
        packages are marked `[library]`. When the language server cannot answer, the result says so and names the tool to use instead.

        Args:
            path: the Python file the name stands in
            line: line from 1; 0: symbol is a name like Class.method, or pattern applies
            symbol: the name on that line
            pattern: a regular expression with one group that marks the name (its first match in path)

        """
        rel, text, position = self._lsp_target(
            path, line, symbol, pattern, "lsp_definition"
        )
        answer = self._ask(
            lambda ops: ops.definition(
                rel,
                position.line,
                position.column,
                text=text,
                include_external=True,
            ),
            list[Location],
        )
        if not answer.ok:
            return self._unavailable(answer, INSTEAD_DEFINITION)
        inside = [place for place in answer.value if not place.external]
        rows = self._place_lines(inside)
        library = places_text(outside_places(answer.value))
        found = "\n".join([*rows, library] if library else rows)
        return clip(found or f"No definition of {symbol or pattern} found.")

    def lsp_references(
        self,
        path: str = "",
        line: int = 0,
        symbol: str = "",
        limit: int = MAX_PLACES,
    ) -> str:
        """Find the uses of a name in the whole project with the language server (more exact than `find_references`, but slower).

        Returns `path:line:column source` lines, the declaration included. When the language server cannot answer, the result says so and names the tool to use
        instead, never an empty list.

        Args:
            path: the Python file the name stands in
            line: line from 1; 0: symbol is a name like Class.method
            symbol: the name on that line
            limit: places to list (default 30, max 200)

        """
        rel, text, position = self._lsp_target(path, line, symbol, "", "lsp_references")
        answer = self._ask(
            lambda ops: ops.references(rel, position.line, position.column, text=text),
            list[Location],
        )
        if not answer.ok:
            return self._unavailable(answer, INSTEAD_REFERENCES)
        rows = self._place_lines(answer.value, max(1, min(limit, MAX_LIMIT)))
        return clip("\n".join(rows) or f"No uses of {symbol} found.")

    def lsp_hover(self, path: str = "", line: int = 0, symbol: str = "") -> str:
        """Show the type and signature of a name with the language server.

        Returns the text the server shows for the name. When the language server cannot answer, the result says so and names the tool to use instead.

        Args:
            path: the Python file the name stands in
            line: line from 1; 0: symbol is a name like Class.method
            symbol: the name on that line

        """
        rel, text, position = self._lsp_target(path, line, symbol, "", "lsp_hover")
        answer = self._ask(
            lambda ops: ops.hover(rel, position.line, position.column, text=text),
            lambda: None,
        )
        if not answer.ok:
            return self._unavailable(answer, INSTEAD_HOVER)
        shown = answer.value.text.strip() if answer.value is not None else ""
        return clip(shown or f"No information about {symbol}.", HOVER_LIMIT)

    def _symbol_cache(self, rel: str) -> SymbolCache | None:
        """Return the cache of the symbol lists for the type server of the project, None when there is none (no cache folder, no server)."""
        if self.index.cache_path is None or self.lsp is None:
            return None
        config = self.lsp.server(ROLE_TYPES, self.root)
        if config is None or not rel:
            return None
        return SymbolCache(
            self.index.cache_path.parent,
            " ".join([*config.command, config.version]),
        )

    def lsp_symbols(
        self,
        path: str = "",
        query: str = "",
        module: str = "",
    ) -> str:
        """List the symbols of a Python file (`path`) or search them in the project (`query`) with the language server; with `module` (for example `requests.api`) list the definitions with signatures of an installed package, read from its source.

        With `path` the result is the outline `L<line> <name>` with methods nested; with `query` (and no path) it is `path:line name` for the project. `query` also
        filters the definitions of a module. When the language server cannot answer, the result says so and names the tool to use instead.

        Args:
            path: a Python file of the project
            query: part of a name to search in the project, or a filter for a module
            module: a module of an installed package, read from its source

        """
        if module:
            folders = site_dirs(self.python)
            found = module_file(folders, module)
            if found is None:
                where = f" in {len(folders)} package folders" if folders else ""
                return f"The module {module} is not installed{where} (or the interpreter of the project is not known)."
            return clip(library_symbols(found, module, query))
        rel = self._python_file(path, "lsp_symbols") if path else ""
        text = ""
        if rel:
            self._refuse_protected(rel)
            text = self.files.read(rel)
        cache = self._symbol_cache(rel)
        kept = cache.get(rel, text) if cache else None
        if kept is not None:
            return clip(kept)
        if rel:
            return self._file_symbols(rel, text, cache)
        return self._project_symbols(query)

    def _file_symbols(self, rel: str, text: str, cache: SymbolCache | None) -> str:
        """Return the outline of one file from the server and keep it for the same text."""
        answer = self._ask(
            lambda ops: ops.document_symbols(rel, text=text), list[Symbol]
        )
        if not answer.ok:
            return self._unavailable(answer, INSTEAD_SYMBOLS)
        rows = _symbol_rows(answer.value, 0)
        if rows and cache:
            cache.put(rel, text, "\n".join(rows))
        return clip("\n".join(rows)) or f"No symbols in {rel}."

    def _project_symbols(self, query: str) -> str:
        """Return the symbols of the project whose name matches the query."""
        answer = self._ask(lambda ops: ops.workspace_symbols(query), list[Symbol])
        if not answer.ok:
            return self._unavailable(answer, INSTEAD_SYMBOLS)
        rows = [
            f"{symbol.path}:{symbol.range.start.line} {symbol.name}"
            for symbol in answer.value[:MAX_SYMBOLS]
            if symbol.path
        ]
        if len(answer.value) > MAX_SYMBOLS:
            rows.append(f"[{len(answer.value) - MAX_SYMBOLS} more]")
        if rows:
            return clip("\n".join(rows))
        if query:
            return f"The language server knows no symbol matching {query}. code_find searches the index by name."
        return "The language server found no symbols."

    # -- diagnostics ----------------------------------------------------------------------

    def _diagnostic_bounds(self, rel: str, symbol: str) -> tuple[int, int, str]:
        """Return `(first, last, name)` of the lines the diagnostics are wanted for: a definition by name (`Class.method`) or lines `from-to`; the whole file without `symbol`."""
        if not symbol:
            return 0, 0, ""
        span = parse_span(symbol)
        if span is not None:
            return span[0], span[1], ""
        _rel, found = self.locate(f"{rel}:{symbol}")
        return found["l"], found["e"], found["n"]

    def _file_findings(
        self,
        rel: str,
        text: str,
        minimum: str,
    ) -> Answer[list[Finding]]:
        """Return the findings of the type server for a text that are at least as severe as `minimum`."""
        answer = self._ask(lambda ops: ops.diagnostics(rel, text), list[Diagnostic])
        wanted = [
            f
            for f in to_findings(answer.value, "ty", "type")
            if severity_rank(f.severity) >= severity_rank(minimum)
        ]
        return Answer(wanted, answer.unavailable, degraded=answer.degraded)

    def _mentioning_texts(self, name: str, skip: str) -> dict[str, str]:
        """Return path to text of the other Python files of the project that contain `name` as a word (at most `LSP_NEIGHBOURS`); protected files are left out."""
        pattern = re.compile(rf"\b{re.escape(name)}\b")
        found: dict[str, str] = {}
        for rel in list(self.index.files):
            if rel == skip or not rel.endswith(".py"):
                continue
            body = self._peek(rel)
            if body is not None and pattern.search(body):
                found[rel] = body
                if len(found) >= LSP_NEIGHBOURS:
                    break
        return found

    def _reference_findings(
        self,
        name: str,
        skip: str,
        minimum: str,
        limit: int,
    ) -> tuple[list[str], str]:
        """Return the findings of the other files at the lines that name `name` (a change of the definition shows as errors at its uses), and the notice of the server when it stopped answering."""
        word = re.compile(rf"\b{re.escape(name)}\b")
        sections: list[str] = []
        for other, body in self._mentioning_texts(name, skip).items():
            answer = self._file_findings(other, body, minimum)
            if not answer.ok:
                return sections, self._unavailable(answer, INSTEAD_DIAGNOSTICS)
            rows = body.split("\n")
            hits = [
                f
                for f in answer.value
                if word.search(rows[f.line - 1] if 0 < f.line <= len(rows) else "")
                or word.search(f.text)
            ]
            if hits:
                sections.append(f"{other}: {count_text(hits)} at places with {name}")
                sections.extend(
                    group_report(
                        other,
                        body,
                        hits,
                        self.index.refresh(other)["symbols"],
                        limit=limit,
                        tool="code_check",
                    ),
                )
        return sections, ""

    def lsp_diagnostics(
        self,
        path: str,
        all_findings: bool = False,
        symbol: str = "",
        min_severity: str = "",
        references: bool = False,
    ) -> str:
        """Show the errors and warnings of the language server for a Python file, grouped by definition.

        Use it for the type findings of a file as they are now on disk. When the language server cannot answer, the result says so and names the tool to use
        instead; it never reports "no errors" for a file that was not checked.

        Args:
            path: the Python file to check
            all_findings: show every finding (otherwise the first ten and a count)
            symbol: only this definition (Class.method) or the lines from-to
            min_severity: error, warning (default), information or hint
            references: also show the findings at places in other files that name symbol

        """
        rel = self._python_file(path, "lsp_diagnostics")
        self._refuse_protected(rel)
        minimum = known_severity(min_severity) if min_severity else "warning"
        if not minimum:
            msg = "min_severity: error, warning, information or hint."
            raise ToolError(msg)
        text = self.files.read(rel)
        first, last, name = self._diagnostic_bounds(rel, symbol)
        limit = ALL_FINDINGS if all_findings else SHOWN_FINDINGS
        answer = self._file_findings(rel, text, minimum)
        if not answer.ok:
            return self._unavailable(answer, INSTEAD_DIAGNOSTICS)
        sections: list[str] = []
        found = [
            f for f in answer.value if f.line >= first and (not last or f.line <= last)
        ]
        if found:
            sections.append(f"{rel}: {count_text(found)}")
            sections.extend(
                group_report(
                    rel,
                    text,
                    found,
                    self.index.refresh(rel)["symbols"],
                    limit=limit,
                    tool="code_check",
                ),
            )
        if references and name:
            more, notice = self._reference_findings(name, rel, minimum, limit)
            sections.extend(more)
            if notice:
                sections.append(f"The check of the other files stopped: {notice}")
        if sections:
            return clip("\n".join(sections))
        where = f" in {symbol}" if symbol else ""
        if minimum == "warning":
            return f"{rel}: no errors or warnings from the language server{where}."
        return (
            f"{rel}: no findings from the language server{where} (from {minimum} up)."
        )

    # -- the servers themselves ----------------------------------------------------------------

    def restart_language_server(
        self,
        name: str = "all",
        restart: bool = True,
    ) -> str:
        """Restart the language servers of the project (use it when a server hangs, does not know files that changed, or the checks were switched off after crashes) and show their state before and after.

        A restart clears the crash count and the "switched off" state. Returns one line per server.

        Args:
            name: all (default), types (ty: types and navigation; also python or ty) or lint (ruff: lint and format; also ruff)
            restart: false only shows the state

        """
        hub = self._hub()
        wanted = name.strip().lower() or "all"
        if wanted == "all":
            roles = [ROLE_TYPES, ROLE_LINT]
        elif wanted in SERVER_ROLES:
            roles = [SERVER_ROLES[wanted]]
        else:
            msg = "name: all, types (also python or ty) or lint (also ruff)."
            raise ToolError(msg)
        return "\n".join(
            self._restart_one(hub, role, restart=restart) for role in roles
        )

    def _restart_one(self, hub: LspHub, role: str, *, restart: bool) -> str:
        """Restart (or only describe) the server of one role; return the line for the model."""
        label = SERVER_LABELS[role]
        try:
            ops = hub.operations(self.root, role)
        except LspUnavailableError as exc:
            return f"Language server {label}: {exc.text()}"
        before = server_state(ops.client)
        if not restart:
            return f"Language server {label}: {before}."
        answer = ops.restart()
        if not answer.ok:
            return f"Language server {label}: before: {before}. Restart failed: {answer.unavailable}"
        return f"Language server {label} restarted. Before: {before}. Now: {server_state(ops.client)}."


def _symbol_rows(symbols: Sequence[Symbol], depth: int) -> list[str]:
    """Return the symbols as `L<line> <name>` rows, nested symbols indented."""
    rows: list[str] = []
    for item in symbols:
        rows.append(f"{'  ' * depth}L{item.selection.start.line} {item.name}")
        rows.extend(_symbol_rows(item.children, depth + 1))
    return rows
