# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""From what a language server sends (JSON, addresses, columns in its encoding) to the plain data of `fachwerk_mcp.lsp.models`.

The `Converter` knows the project root, the negotiated position encoding and the texts of the documents that are open with candidate text (an unsaved
version differs from the disk, and the server counts columns in the text it has). Files it has no candidate text for are read from the disk once.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.lsp import policy
from fachwerk_mcp.lsp.models import (
    CallEdge,
    CodeAction,
    CompletionItem,
    Diagnostic,
    FileEdit,
    HierarchyItem,
    Hover,
    InlayHint,
    Location,
    Position,
    Range,
    ResourceOp,
    SignatureHelp,
    SignatureInfo,
    Symbol,
    TextEdit,
    WorkspaceEdit,
)
from fachwerk_mcp.lsp.positions import split_lines

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fachwerk_mcp.lsp.positions import PositionCodec

SEVERITIES = {1: "error", 2: "warning", 3: "information", 4: "hint"}
DIAGNOSTIC_TAGS = {1: "unnecessary", 2: "deprecated"}
SYMBOL_KINDS = {
    1: "file",
    2: "module",
    3: "namespace",
    4: "package",
    5: "class",
    6: "method",
    7: "property",
    8: "field",
    9: "constructor",
    10: "enum",
    11: "interface",
    12: "function",
    13: "variable",
    14: "constant",
    15: "string",
    16: "number",
    17: "boolean",
    18: "array",
    19: "object",
    20: "key",
    21: "null",
    22: "enum member",
    23: "struct",
    24: "event",
    25: "operator",
    26: "type parameter",
}
COMPLETION_KINDS = {
    1: "text",
    2: "method",
    3: "function",
    4: "constructor",
    5: "field",
    6: "variable",
    7: "class",
    8: "interface",
    9: "module",
    10: "property",
    11: "unit",
    12: "value",
    13: "enum",
    14: "keyword",
    15: "snippet",
    16: "color",
    17: "file",
    18: "reference",
    19: "folder",
    20: "enum member",
    21: "constant",
    22: "struct",
    23: "event",
    24: "operator",
    25: "type parameter",
}
INLAY_KINDS = {1: "type", 2: "parameter"}
MAX_ITEMS = 500
PAIR = 2


def _as_dict(value: object) -> dict[str, Any]:
    """Return a value that should be a JSON object as a dict (an empty one when it is not)."""
    return value if isinstance(value, dict) else {}


def _as_list(value: object) -> list[Any]:
    """Return a value that should be a JSON array as a list (an empty one when it is not)."""
    return value if isinstance(value, list) else []


def _int(value: object, default: int = 0) -> int:
    """Return an integer field (booleans and other types give the default)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else default


class Converter:
    """Reads the places of the answers of one server for one project."""

    def __init__(
        self,
        root: Path,
        codec: PositionCodec,
        overlay: Mapping[str, str] | None = None,
    ) -> None:
        """Take the project root, the position codec and the candidate texts (relative path to text) of the documents that are open."""
        self.root = root.resolve()
        self.codec = codec
        self.overlay = dict(overlay or {})
        self._lines: dict[str, list[str]] = {}

    # -- addresses -------------------------------------------------------------

    def place(self, uri: object) -> tuple[str, bool] | None:
        """Return `(path, external)` of a `file:` address: relative to the root for a place inside it, absolute for one outside; None for anything else."""
        path = policy.uri_to_path(uri)
        if path is None:
            return None
        try:
            return Path(path).relative_to(self.root).as_posix(), False
        except ValueError:
            pass
        if policy.inside(path, str(self.root)):
            try:
                return Path(path).resolve().relative_to(self.root).as_posix(), False
            except ValueError:
                return None
        return path, True

    def uri(self, rel: str) -> str:
        """Return the address of a file of the project."""
        return policy.path_to_uri(str(self.root / rel))

    def lines_of(self, path: str, *, external: bool = False) -> list[str]:
        """Return the lines of a file: the candidate text when there is one, else the file on the disk (empty lines when it cannot be read)."""
        key = f"{'x' if external else 'r'}:{path}"
        if key not in self._lines:
            if not external and path in self.overlay:
                text = self.overlay[path]
            else:
                try:
                    full = Path(path) if external else self.root / path
                    text = full.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""
            self._lines[key] = split_lines(text)
        return self._lines[key]

    # -- positions -------------------------------------------------------------

    def to_server(self, text: str, position: Position) -> dict[str, int]:
        """Return the server's position for a position in a text."""
        rows = split_lines(text)
        row = rows[position.line - 1] if 1 <= position.line <= len(rows) else ""
        return {
            "line": max(position.line - 1, 0),
            "character": self.codec.to_server(row, max(position.column - 1, 0)),
        }

    def position(self, lines: list[str], raw: object) -> Position:
        """Return the position of a server position in a file whose lines are given."""
        data = _as_dict(raw)
        line = max(_int(data.get("line")), 0)
        units = max(_int(data.get("character")), 0)
        row = lines[line] if line < len(lines) else ""
        return Position(line + 1, self.codec.from_server(row, units) + 1)

    def range(self, lines: list[str], raw: object) -> Range:
        """Return the range of a server range in a file whose lines are given."""
        data = _as_dict(raw)
        return Range(
            self.position(lines, data.get("start")),
            self.position(lines, data.get("end")),
        )

    def range_in(self, uri: object, raw: object) -> tuple[Range, str, bool] | None:
        """Return the range, path and external flag of a range in the file at an address; None when the address is no file."""
        found = self.place(uri)
        if found is None:
            return None
        path, external = found
        return self.range(self.lines_of(path, external=external), raw), path, external

    # -- places ------------------------------------------------------------------

    def location(self, item: object, *, external_ok: bool = False) -> Location | None:
        """Return a `Location` or `LocationLink` of the server as a `Location` (the name of a link, not its whole body)."""
        data = _as_dict(item)
        uri = data.get("uri") or data.get("targetUri")
        raw = (
            data.get("range")
            or data.get("targetSelectionRange")
            or data.get("targetRange")
        )
        if uri is None or raw is None:
            return None
        found = self.range_in(uri, raw)
        if found is None:
            return None
        rng, path, external = found
        if external and not external_ok:
            return None
        return Location(path, rng, external)

    def locations(self, result: object, *, external_ok: bool = False) -> list[Location]:
        """Return the places of an answer (one place, a list, or nothing), without duplicates, in the order of the server."""
        items = (
            result
            if isinstance(result, list)
            else [result] if isinstance(result, dict) else []
        )
        found: list[Location] = []
        for item in items[:MAX_ITEMS]:
            place = self.location(item, external_ok=external_ok)
            if place is not None and place not in found:
                found.append(place)
        return found

    # -- the kinds of answers --------------------------------------------------------

    def diagnostics(self, items: object, rel: str) -> list[Diagnostic]:
        """Return the diagnostics of a document of the project."""
        lines = self.lines_of(rel)
        found = []
        for raw in _as_list(items)[:MAX_ITEMS]:
            data = _as_dict(raw)
            if not data:
                continue
            code = data.get("code")
            tags = tuple(
                DIAGNOSTIC_TAGS[t]
                for t in _as_list(data.get("tags"))
                if t in DIAGNOSTIC_TAGS
            )
            found.append(
                Diagnostic(
                    self.range(lines, data.get("range")),
                    SEVERITIES.get(_int(data.get("severity"), 1), "error"),
                    "" if code is None else str(code),
                    str(data.get("message", "")).strip(),
                    str(data.get("source") or ""),
                    tags,
                ),
            )
        return found

    def hover(self, result: object, rel: str) -> Hover | None:
        """Return the text of a hover answer (markdown or plain text), None when there is nothing to say."""
        data = _as_dict(result)
        contents = data.get("contents")
        parts: list[str] = []
        for item in contents if isinstance(contents, list) else [contents]:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("value"), str):
                parts.append(item["value"])
        text = "\n\n".join(p.strip() for p in parts if p.strip())
        if not text:
            return None
        rng = self.range(self.lines_of(rel), data["range"]) if "range" in data else None
        return Hover(text, rng)

    def symbols(self, result: object, rel: str = "") -> list[Symbol]:
        """Return the symbols of a document (nested) or of a workspace search (flat, with the file of each)."""
        found = []
        for raw in _as_list(result)[:MAX_ITEMS]:
            symbol = self._symbol(_as_dict(raw), rel)
            if symbol is not None:
                found.append(symbol)
        return found

    def _symbol(self, data: dict[str, Any], rel: str) -> Symbol | None:
        """Read one `DocumentSymbol`, `SymbolInformation` or `WorkspaceSymbol`."""
        name = data.get("name")
        if not isinstance(name, str):
            return None
        kind = SYMBOL_KINDS.get(_int(data.get("kind")), "")
        container = str(data.get("containerName") or "")
        place = _as_dict(data.get("location"))
        if "location" in data:
            found = (
                self.range_in(place.get("uri"), place.get("range"))
                if "range" in place
                else None
            )
            if found is None:
                return None
            rng, path, external = found
            if external:
                return None
            return Symbol(name, kind, rng, rng, path, container)
        lines = self.lines_of(rel)
        rng = self.range(lines, data.get("range"))
        selection = self.range(lines, data.get("selectionRange") or data.get("range"))
        children = tuple(
            s
            for s in (
                self._symbol(_as_dict(c), rel) for c in _as_list(data.get("children"))
            )
            if s is not None
        )
        return Symbol(
            name,
            kind,
            rng,
            selection,
            rel,
            container,
            str(data.get("detail") or ""),
            children,
        )

    def text_edits(
        self, items: object, rel: str, text: str | None = None
    ) -> tuple[TextEdit, ...]:
        """Return the text edits of one document; `text` is the text the server counted its columns in (else the candidate text or the disk)."""
        lines = split_lines(text) if text is not None else self.lines_of(rel)
        edits = []
        for raw in _as_list(items)[: MAX_ITEMS * 10]:
            data = _as_dict(raw)
            if "range" in data and isinstance(data.get("newText"), str):
                edits.append(
                    TextEdit(self.range(lines, data["range"]), data["newText"])
                )
        return tuple(edits)

    def workspace_edit(self, result: object) -> WorkspaceEdit:
        """Return a workspace edit (`changes` or `documentChanges`) without the edits of files outside the project."""
        data = _as_dict(result)
        per_file: dict[str, list[TextEdit]] = {}
        operations: list[ResourceOp] = []
        changes = _as_dict(data.get("changes"))
        for uri, edits in changes.items():
            self._collect(per_file, uri, edits)
        for change in _as_list(data.get("documentChanges")):
            entry = _as_dict(change)
            kind = entry.get("kind")
            if kind in ("create", "delete"):
                path = self._inside(entry.get("uri"))
                if path is not None:
                    operations.append(ResourceOp(str(kind), path))
            elif kind == "rename":
                old, new = self._inside(entry.get("oldUri")), self._inside(
                    entry.get("newUri")
                )
                if old is not None and new is not None:
                    operations.append(ResourceOp("rename", old, new))
            else:
                document = _as_dict(entry.get("textDocument"))
                self._collect(per_file, document.get("uri"), entry.get("edits"))
        files = tuple(
            FileEdit(path, tuple(edits)) for path, edits in sorted(per_file.items())
        )
        return WorkspaceEdit(files, tuple(operations))

    def _inside(self, uri: object) -> str | None:
        """Return the relative path of an address inside the project, None for anything else."""
        found = self.place(uri)
        return found[0] if found is not None and not found[1] else None

    def _collect(
        self, per_file: dict[str, list[TextEdit]], uri: object, edits: object
    ) -> None:
        """Add the text edits for the file at an address (a file outside the project is dropped)."""
        path = self._inside(uri)
        if path is None:
            return
        cleaned = [_as_dict(e) for e in _as_list(edits)]
        per_file.setdefault(path, []).extend(self.text_edits(cleaned, path))

    def code_actions(self, result: object) -> list[CodeAction]:
        """Return the code actions that carry an edit (commands that run something in the server are not actions we offer)."""
        found = []
        for raw in _as_list(result)[:MAX_ITEMS]:
            data = _as_dict(raw)
            edit = self.workspace_edit(data.get("edit"))
            if data.get("edit") is not None and isinstance(data.get("title"), str):
                found.append(
                    CodeAction(data["title"], str(data.get("kind") or ""), edit)
                )
        return found

    def item(self, raw: object) -> HierarchyItem | None:
        """Read a call or type hierarchy item."""
        data = _as_dict(raw)
        found = self.range_in(data.get("uri"), data.get("selectionRange"))
        if found is None or not isinstance(data.get("name"), str):
            return None
        selection, path, external = found
        full = self.range(
            self.lines_of(path, external=external),
            data.get("range") or data.get("selectionRange"),
        )
        return HierarchyItem(
            data["name"],
            SYMBOL_KINDS.get(_int(data.get("kind")), ""),
            str(data.get("detail") or ""),
            Location(path, selection, external),
            full,
        )

    def calls(self, result: object, key: str, origin: HierarchyItem) -> list[CallEdge]:
        """Read `callHierarchy/incomingCalls` (`key` `from`) or `outgoingCalls` (`key` `to`) for the call hierarchy item `origin`.

        The call sites (`fromRanges`) lie in the file of the caller: the neighbour itself for incoming calls, `origin` for outgoing ones.
        """
        edges = []
        for raw in _as_list(result)[:MAX_ITEMS]:
            data = _as_dict(raw)
            item = self.item(data.get(key))
            if item is None:
                continue
            caller = item if key == "from" else origin
            lines = self.lines_of(
                caller.location.path, external=caller.location.external
            )
            sites = tuple(
                self.range(lines, r) for r in _as_list(data.get("fromRanges"))
            )
            edges.append(CallEdge(item, sites))
        return edges

    def inlay_hints(self, result: object, rel: str) -> list[InlayHint]:
        """Read inlay hints of a document."""
        lines = self.lines_of(rel)
        found = []
        for raw in _as_list(result)[: MAX_ITEMS * 2]:
            data = _as_dict(raw)
            label = data.get("label")
            if isinstance(label, list):
                text = "".join(str(_as_dict(part).get("value", "")) for part in label)
            else:
                text = str(label or "")
            if text:
                found.append(
                    InlayHint(
                        self.position(lines, data.get("position")),
                        text,
                        INLAY_KINDS.get(_int(data.get("kind")), ""),
                    ),
                )
        return found

    @staticmethod
    def _doc(value: object) -> str:
        """Read a documentation field (text or markup)."""
        if isinstance(value, str):
            return value.strip()
        return str(_as_dict(value).get("value", "")).strip()

    @staticmethod
    def _parameter(signature: str, raw: object) -> str:
        """Read the label of a parameter: text, or a pair of offsets into the label of the signature."""
        label = _as_dict(raw).get("label")
        if isinstance(label, str):
            return label
        if (
            isinstance(label, list)
            and len(label) == PAIR
            and all(isinstance(n, int) for n in label)
        ):
            return signature[label[0] : label[1]]
        return ""

    def signature_help(self, result: object) -> SignatureHelp | None:
        """Read a signature help answer; None when there is no signature."""
        data = _as_dict(result)
        signatures = []
        for raw in _as_list(data.get("signatures")):
            sig = _as_dict(raw)
            if not isinstance(sig.get("label"), str):
                continue
            params = tuple(
                label
                for label in (
                    self._parameter(sig["label"], q)
                    for q in _as_list(sig.get("parameters"))
                )
                if label
            )
            signatures.append(
                SignatureInfo(sig["label"], self._doc(sig.get("documentation")), params)
            )
        if not signatures:
            return None
        active = data.get("activeParameter")
        return SignatureHelp(
            tuple(signatures),
            _int(data.get("activeSignature")),
            active if isinstance(active, int) else None,
        )

    def completions(self, result: object) -> list[CompletionItem]:
        """Read a completion answer (a list or a `CompletionList`)."""
        raw = _as_dict(result).get("items") if isinstance(result, dict) else result
        found = []
        for entry in _as_list(raw)[: MAX_ITEMS * 4]:
            data = _as_dict(entry)
            if isinstance(data.get("label"), str):
                found.append(
                    CompletionItem(
                        data["label"],
                        COMPLETION_KINDS.get(_int(data.get("kind")), ""),
                        str(data.get("detail") or ""),
                        self._doc(data.get("documentation")),
                    ),
                )
        return found
