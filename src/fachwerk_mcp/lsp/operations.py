# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What the tools ask a language server, as plain Python.

The operations are: definition, references, hover, symbols, diagnostics, rename, implementations, call and type hierarchy, inlay hints, signature help, members,
symbols of the workspace, the edits a file move needs, formatting and safe fixes.

Every operation returns an `Answer`: the value, or the sentence that says why the server could not answer (`language-server checks unavailable: ...`). A server
that is missing, crashed or switched off after crashing is no exception; a call that goes wrong because of its own arguments (a file outside the project, a
file that cannot be read) is a `ValueError`; a cancelled call raises `CallCancelledError`.

Positions are 1-based lines and columns in characters. Edits are returned, never applied: `rename` and `will_rename_files` give a `WorkspaceEdit`, and the write
gate decides what to do with it. Code actions that only silence a finding (`# type: ignore`, `# ty: ignore`, `# noqa`) are removed from every answer.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.lsp import policy
from fachwerk_mcp.lsp.client import Cause, LspUnavailableError
from fachwerk_mcp.lsp.models import (
    Answer,
    CallTree,
    Position,
    Range,
    TypeHierarchy,
    WorkspaceEdit,
)
from fachwerk_mcp.lsp.positions import apply_edits, split_lines, whole_range
from fachwerk_mcp.lsp.suppress import drop_suppressions

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from fachwerk_mcp.lsp.client import LspClient
    from fachwerk_mcp.lsp.convert import Converter
    from fachwerk_mcp.lsp.models import (
        CodeAction,
        CompletionItem,
        Diagnostic,
        HierarchyItem,
        Hover,
        InlayHint,
        Location,
        SignatureHelp,
        Symbol,
    )

#: the code actions that fix a file as a whole: imports first, then everything that can be fixed safely (each one against the text the previous one left)
FIX_KINDS = ("source.organizeImports.ruff", "source.fixAll.ruff")
#: what a call hierarchy and a type hierarchy answer at most
MAX_HIERARCHY = 200
INCOMING = "incoming"
OUTGOING = "outgoing"
SUPERTYPES = "supertypes"
SUBTYPES = "subtypes"
BOTH = "both"


class Operations:
    """The operations of one `LspClient`; the type server (`ty`) offers all of them, the lint server (`ruff`) diagnostics, formatting and fixes."""

    def __init__(self, client: LspClient) -> None:
        """Take the client the operations talk to."""
        self.client = client

    # -- plumbing ----------------------------------------------------------------

    def _run[T](self, action: Callable[[], T], empty: T) -> Answer[T]:
        """Run an action; when the server was lost during it, once more on a restarted server; turn `LspUnavailableError` into an answer that says so."""
        error = LspUnavailableError("the server did not answer")
        for attempt in (1, 2):
            try:
                return Answer(action())
            except LspUnavailableError as exc:
                error = exc
                if exc.retry and attempt == 1 and not self.client.degraded:
                    continue
                break
        self.client.settle()
        degraded = error.degraded or self.client.degraded
        return Answer(
            empty,
            error.text(),
            degraded=degraded,
            cause=str(Cause.SWITCHED_OFF if degraded else error.cause),
        )

    def _need(self, provider: str, what: str, method: str = "") -> None:
        """Raise when the server does not offer a feature."""
        with self.client.session():  # the capabilities are known once the server runs
            offered = self.client.supports(provider, method)
        if not offered:
            msg = f"{self.client.name} does not offer {what}"
            raise LspUnavailableError(msg)

    def _rel(self, rel: str) -> str:
        """Check that a path names a place inside the project and return it unchanged."""
        full = self.client.root / rel
        if not rel or not policy.inside(str(full), str(self.client.root)):
            msg = f"{rel!r} is not a file of the project"
            raise ValueError(msg)
        return rel

    def _body(self, rel: str, text: str | None) -> str:
        """Return the candidate text, or the text of the file on the disk."""
        self._rel(rel)
        if text is not None:
            return text
        try:
            return (self.client.root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            msg = f"{rel} cannot be read ({type(exc).__name__})"
            raise ValueError(msg) from None

    @contextlib.contextmanager
    def _at(
        self,
        rel: str,
        text: str | None,
        position: Position | None = None,
    ) -> Iterator[tuple[str, Converter, dict[str, Any]]]:
        """Open the document (candidate text or disk) and yield its text, a converter, and the parameters `textDocument` and `position`."""
        body = self._body(rel, text)
        with self.client.document(rel, body) as uri:
            conv = self.client.converter({rel: body})
            params: dict[str, Any] = {"textDocument": {"uri": uri}}
            if position is not None:
                params["position"] = conv.to_server(body, position)
            yield body, conv, params

    # -- navigation ---------------------------------------------------------------

    def definition(
        self,
        rel: str,
        line: int,
        column: int,
        *,
        text: str | None = None,
        include_external: bool = False,
    ) -> Answer[list[Location]]:
        """Return where the name at a place is defined; with `include_external` also places in installed packages (absolute path, `external`)."""

        def action() -> list[Location]:
            self._need("definitionProvider", "definitions")
            with self._at(rel, text, Position(line, column)) as (_body, conv, params):
                raw = self.client.request(
                    "textDocument/definition",
                    params,
                    keep_outside=include_external,
                )
                return conv.locations(raw, external_ok=include_external)

        return self._run(action, [])

    def implementation(
        self,
        rel: str,
        line: int,
        column: int,
        *,
        text: str | None = None,
    ) -> Answer[list[Location]]:
        """Return the implementations of the class or method at a place (the subclasses that define it)."""

        def action() -> list[Location]:
            self._need("implementationProvider", "implementations")
            with self._at(rel, text, Position(line, column)) as (_body, conv, params):
                raw = self.client.request("textDocument/implementation", params)
                return conv.locations(raw)

        return self._run(action, [])

    def references(
        self,
        rel: str,
        line: int,
        column: int,
        *,
        text: str | None = None,
        include_declaration: bool = True,
    ) -> Answer[list[Location]]:
        """Return the uses of the name at a place, in the whole project."""

        def action() -> list[Location]:
            self._need("referencesProvider", "references")
            with self._at(rel, text, Position(line, column)) as (_body, conv, params):
                params["context"] = {"includeDeclaration": include_declaration}
                raw = self.client.request("textDocument/references", params)
                return conv.locations(raw)

        return self._run(action, [])

    def hover(
        self,
        rel: str,
        line: int,
        column: int,
        *,
        text: str | None = None,
    ) -> Answer[Hover | None]:
        """Return the type or signature the server shows for the name at a place."""

        def action() -> Hover | None:
            self._need("hoverProvider", "hover")
            with self._at(rel, text, Position(line, column)) as (_body, conv, params):
                return conv.hover(
                    self.client.request("textDocument/hover", params), rel
                )

        return self._run(action, None)

    def document_symbols(
        self,
        rel: str,
        *,
        text: str | None = None,
    ) -> Answer[list[Symbol]]:
        """Return the symbols of a file (classes with their methods nested)."""

        def action() -> list[Symbol]:
            self._need("documentSymbolProvider", "document symbols")
            with self._at(rel, text) as (_body, conv, params):
                return conv.symbols(
                    self.client.request("textDocument/documentSymbol", params), rel
                )

        return self._run(action, [])

    def workspace_symbols(self, query: str) -> Answer[list[Symbol]]:
        """Return the symbols of the project whose name matches a query (does it exist already?)."""

        def action() -> list[Symbol]:
            self._need("workspaceSymbolProvider", "workspace symbols")
            with self.client.session():
                raw = self.client.request("workspace/symbol", {"query": query})
                return self.client.converter().symbols(raw)

        return self._run(action, [])

    def signature_help(
        self,
        rel: str,
        line: int,
        column: int,
        *,
        text: str | None = None,
    ) -> Answer[SignatureHelp | None]:
        """Return the signatures of the call at a place (the cursor stands inside the parentheses)."""

        def action() -> SignatureHelp | None:
            self._need("signatureHelpProvider", "signature help")
            with self._at(rel, text, Position(line, column)) as (_body, conv, params):
                return conv.signature_help(
                    self.client.request("textDocument/signatureHelp", params)
                )

        return self._run(action, None)

    def members(
        self,
        rel: str,
        line: int,
        column: int,
        *,
        text: str | None = None,
    ) -> Answer[list[CompletionItem]]:
        """Return the names that fit at a place: after `obj.` the real attributes and methods of `obj`."""

        def action() -> list[CompletionItem]:
            self._need("completionProvider", "completion")
            with self._at(rel, text, Position(line, column)) as (body, conv, params):
                rows = split_lines(body)
                row = rows[line - 1] if 1 <= line <= len(rows) else ""
                after_dot = row[max(column - 2, 0) : max(column - 1, 0)] == "."
                params["context"] = (
                    {"triggerKind": 2, "triggerCharacter": "."}
                    if after_dot
                    else {"triggerKind": 1}
                )
                return conv.completions(
                    self.client.request("textDocument/completion", params)
                )

        return self._run(action, [])

    def inlay_hints(
        self,
        rel: str,
        *,
        text: str | None = None,
        first_line: int = 1,
        last_line: int | None = None,
    ) -> Answer[list[InlayHint]]:
        """Return the types the server infers and the parameter names of calls, for a range of lines (default: the whole file)."""

        def action() -> list[InlayHint]:
            self._need("inlayHintProvider", "inlay hints")
            with self._at(rel, text) as (body, conv, params):
                rows = split_lines(body)
                stop = len(rows) if last_line is None else min(last_line, len(rows))
                span = Range(
                    Position(max(first_line, 1), 1),
                    Position(stop, len(rows[stop - 1]) + 1),
                )
                params["range"] = {
                    "start": conv.to_server(body, span.start),
                    "end": conv.to_server(body, span.end),
                }
                return conv.inlay_hints(
                    self.client.request("textDocument/inlayHint", params), rel
                )

        return self._run(action, [])

    # -- hierarchies --------------------------------------------------------------------

    def call_hierarchy(
        self,
        rel: str,
        line: int,
        column: int,
        direction: str = INCOMING,
        *,
        text: str | None = None,
    ) -> Answer[CallTree]:
        """Return who calls the function at a place (`incoming`), or what it calls (`outgoing`): the impact of a change."""
        method = (
            "callHierarchy/incomingCalls"
            if direction == INCOMING
            else "callHierarchy/outgoingCalls"
        )
        key = "from" if direction == INCOMING else "to"

        def action() -> CallTree:
            self._need("callHierarchyProvider", "call hierarchy")
            with self._at(rel, text, Position(line, column)) as (_body, conv, params):
                prepared = self.client.request(
                    "textDocument/prepareCallHierarchy", params
                )
                roots: list[HierarchyItem] = []
                edges: list[Any] = []
                for raw in (
                    prepared[:MAX_HIERARCHY] if isinstance(prepared, list) else []
                ):
                    root = conv.item(raw)
                    if root is None:
                        continue
                    roots.append(root)
                    result = self.client.request(method, {"item": raw})
                    edges.extend(
                        e for e in conv.calls(result, key, root) if e not in edges
                    )
                return CallTree(direction, tuple(roots), tuple(edges))

        return self._run(action, CallTree(direction))

    def type_hierarchy(
        self,
        rel: str,
        line: int,
        column: int,
        direction: str = BOTH,
        *,
        text: str | None = None,
    ) -> Answer[TypeHierarchy]:
        """Return the base classes (`supertypes`) and the subclasses (`subtypes`) of the class at a place; every class once (ty reports subclasses twice)."""

        def action() -> TypeHierarchy:
            self._need("typeHierarchyProvider", "type hierarchy")
            with self._at(rel, text, Position(line, column)) as (_body, conv, params):
                prepared = self.client.request(
                    "textDocument/prepareTypeHierarchy", params
                )
                roots: list[HierarchyItem] = []
                supers: list[HierarchyItem] = []
                subs: list[HierarchyItem] = []
                for raw in (
                    prepared[:MAX_HIERARCHY] if isinstance(prepared, list) else []
                ):
                    root = conv.item(raw)
                    if root is None:
                        continue
                    roots.append(root)
                    if direction in (SUPERTYPES, BOTH):
                        supers.extend(
                            self._related(conv, "typeHierarchy/supertypes", raw)
                        )
                    if direction in (SUBTYPES, BOTH):
                        subs.extend(self._related(conv, "typeHierarchy/subtypes", raw))
                return TypeHierarchy(
                    tuple(unique_items(roots)),
                    tuple(unique_items(supers)),
                    tuple(unique_items(subs)),
                )

        return self._run(action, TypeHierarchy())

    def _related(
        self, conv: Converter, method: str, raw: object
    ) -> list[HierarchyItem]:
        """Ask for the supertypes or subtypes of a prepared item."""
        result = self.client.request(method, {"item": raw})
        items = (
            conv.item(entry)
            for entry in (result if isinstance(result, list) else [])[:MAX_HIERARCHY]
        )
        return [item for item in items if item is not None]

    # -- diagnostics and edits ----------------------------------------------------------------

    def diagnostics(
        self,
        rel: str,
        text: str | None = None,
        *,
        overlay: Mapping[str, str] | None = None,
        seconds: float | None = None,
    ) -> Answer[list[Diagnostic]]:
        """Return the diagnostics of a candidate text (default: the file on disk) as the server sees it.

        `overlay` are more candidate texts (a batch of changes over several files) that are open on the server for the time of the check.
        `seconds` is a hard limit for the answer (without it the first answer after a start gets more time).
        """

        def action() -> list[Diagnostic]:
            body = self._body(rel, text)
            with self.client.document(rel, body, overlay) as uri:
                conv = self.client.converter({**(overlay or {}), rel: body})
                return conv.diagnostics(
                    self.client.diagnostics_of(uri, seconds, hard=seconds is not None),
                    rel,
                )

        return self._run(action, [])

    def rename(
        self,
        rel: str,
        line: int,
        column: int,
        new_name: str,
        *,
        text: str | None = None,
    ) -> Answer[WorkspaceEdit]:
        """Return the edits that rename the name at a place everywhere in the project; nothing is applied."""

        def action() -> WorkspaceEdit:
            self._need("renameProvider", "rename")
            with self._at(rel, text, Position(line, column)) as (_body, conv, params):
                params["newName"] = new_name
                return conv.workspace_edit(
                    self.client.request("textDocument/rename", params)
                )

        return self._run(action, WorkspaceEdit())

    def will_rename_files(
        self, renames: Sequence[tuple[str, str]]
    ) -> Answer[WorkspaceEdit]:
        """Return the edits that keep the imports right when files move (`(old path, new path)` pairs); nothing is applied."""

        def action() -> WorkspaceEdit:
            with self.client.session():
                workspace = self.client.capabilities.get("workspace")
            files = (
                workspace.get("fileOperations") if isinstance(workspace, dict) else None
            )
            if not isinstance(files, dict) or not files.get("willRename"):
                msg = f"{self.client.name} does not offer edits for moved files"
                raise LspUnavailableError(msg)
            for old, new in renames:
                self._rel(old)
                self._rel(new)
            params = {
                "files": [
                    {"oldUri": self.client.uri(old), "newUri": self.client.uri(new)}
                    for old, new in renames
                ],
            }
            with self.client.session():
                raw = self.client.request("workspace/willRenameFiles", params)
                return self.client.converter().workspace_edit(raw)

        return self._run(action, WorkspaceEdit())

    def code_actions(
        self,
        rel: str,
        text: str | None = None,
        *,
        span: Range | None = None,
        only: Sequence[str] = (),
    ) -> Answer[list[CodeAction]]:
        """Return the fixes the server offers for a range (default: the whole file); actions that only silence a finding are left out."""

        def action() -> list[CodeAction]:
            self._need("codeActionProvider", "code actions")
            body = self._body(rel, text)
            with self.client.document(rel, body) as uri:
                conv = self.client.converter({rel: body})
                wanted = span or whole_range(body)
                raw_range = {
                    "start": conv.to_server(body, wanted.start),
                    "end": conv.to_server(body, wanted.end),
                }
                context: dict[str, Any] = {"diagnostics": []}
                if not only or any(kind.startswith("quickfix") for kind in only):
                    context["diagnostics"] = [
                        d
                        for d in self.client.diagnostics_of(uri)
                        if _overlaps(d.get("range"), raw_range)
                    ]
                if only:
                    context["only"] = list(only)
                raw = self.client.request(
                    "textDocument/codeAction",
                    {
                        "textDocument": {"uri": uri},
                        "range": raw_range,
                        "context": context,
                    },
                )
                actions = conv.code_actions(raw)
                texts = {rel: body}
                for found in actions:
                    for path in found.edit.paths():
                        texts.setdefault(path, "\n".join(conv.lines_of(path)))
                return drop_suppressions(actions, texts)

        return self._run(action, [])

    # -- formatting and fixing (the lint server) ---------------------------------------------------

    def format(self, rel: str, text: str) -> Answer[str]:
        """Return the text formatted by the server."""

        def action() -> str:
            self._need("documentFormattingProvider", "formatting")
            with self._at(rel, text) as (body, conv, params):
                params["options"] = {"tabSize": 4, "insertSpaces": True}
                raw = self.client.request("textDocument/formatting", params)
                edits = conv.text_edits(raw, rel, body)
                return apply_edits(body, edits) if edits else body

        return self._run(action, text)

    def fix(
        self,
        rel: str,
        text: str,
        kinds: Sequence[str] = FIX_KINDS,
    ) -> Answer[str]:
        """Return the text with the safe fixes of the server applied (organize imports, then fix all).

        The server computes the edits of an action against the document as it was opened, so each action gets the document as the previous one left it; edits
        computed on the original text must never be applied to a changed one. An action that only adds suppression comments is not applied.
        """

        def action() -> str:
            self._need("codeActionProvider", "code actions")
            current = text
            for kind in kinds:
                with self.client.document(rel, current) as uri:
                    conv = self.client.converter({rel: current})
                    whole = whole_range(current)
                    raw = self.client.request(
                        "textDocument/codeAction",
                        {
                            "textDocument": {"uri": uri},
                            "range": {
                                "start": conv.to_server(current, whole.start),
                                "end": conv.to_server(current, whole.end),
                            },
                            "context": {"diagnostics": [], "only": [kind]},
                        },
                    )
                    actions = drop_suppressions(conv.code_actions(raw), {rel: current})
                for found in actions:
                    edits = [
                        e for f in found.edit.files if f.path == rel for e in f.edits
                    ]
                    if edits:
                        current = apply_edits(current, edits)
                        break
            return current

        return self._run(action, text)

    # -- the server itself -------------------------------------------------------------------------------

    def restart(self) -> Answer[dict[str, Any]]:
        """Restart the server and forget crashes and the degraded state."""

        def action() -> dict[str, Any]:
            self.client.restart()
            return self.client.status()

        return self._run(action, self.client.status())

    def status(self) -> dict[str, Any]:
        """Return the state of the server (running, degraded and why, crashes, memory, the end of stderr)."""
        return self.client.status()


def unique_items(items: Sequence[HierarchyItem]) -> list[HierarchyItem]:
    """Return the items of a hierarchy without repeats (same file, same name at the same place), in the order they came."""
    seen: set[tuple[str, str, int, int]] = set()
    found = []
    for item in items:
        key = (item.location.path, item.name, item.location.line, item.location.column)
        if key not in seen:
            seen.add(key)
            found.append(item)
    return found


def _overlaps(raw: object, span: Mapping[str, Any]) -> bool:
    """Tell whether the range of a raw diagnostic touches a raw range."""
    if not isinstance(raw, dict):
        return False
    try:
        start = (raw["start"]["line"], raw["start"]["character"])
        end = (raw["end"]["line"], raw["end"]["character"])
        low = (span["start"]["line"], span["start"]["character"])
        high = (span["end"]["line"], span["end"]["character"])
    except (KeyError, TypeError):
        return False
    return start <= high and end >= low


__all__ = [
    "BOTH",
    "FIX_KINDS",
    "INCOMING",
    "OUTGOING",
    "SUBTYPES",
    "SUPERTYPES",
    "Operations",
    "unique_items",
]
