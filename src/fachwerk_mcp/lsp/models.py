# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Plain Python data for what the language servers answer: no JSON-RPC type leaves the `lsp` package.

Lines and columns are 1-based and count characters (code points). A `Location` inside the project has a path relative to the project root (`pkg/mod.py`,
with `/`); one outside it (a package in the virtual environment, the standard library) has the absolute path and `external` set, and appears only where the
caller asked for external places.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, order=True)
class Position:
    """A place in a text: line and column, both from 1, the column in characters."""

    line: int
    column: int


@dataclass(frozen=True, order=True)
class Range:
    """A span of text: from `start` up to (not including) `end`."""

    start: Position
    end: Position


@dataclass(frozen=True, order=True)
class Location:
    """A span in a file: the path relative to the project root, or the absolute path of a file outside it (`external`)."""

    path: str
    range: Range
    external: bool = False

    @property
    def line(self) -> int:
        """Return the first line of the span."""
        return self.range.start.line

    @property
    def column(self) -> int:
        """Return the first column of the span."""
        return self.range.start.column


@dataclass(frozen=True)
class Diagnostic:
    """One finding of a server for a text."""

    range: Range
    severity: str
    code: str
    message: str
    source: str = ""
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Hover:
    """What a server says about the name at a place (text, usually the signature)."""

    text: str
    range: Range | None = None


@dataclass(frozen=True)
class Symbol:
    """A named thing: a class, function, variable. `children` nest (methods in a class); a workspace symbol has the `path` it is in."""

    name: str
    kind: str
    range: Range
    selection: Range
    path: str = ""
    container: str = ""
    detail: str = ""
    children: tuple[Symbol, ...] = ()


@dataclass(frozen=True)
class TextEdit:
    """Replace a span of text with `new_text`."""

    range: Range
    new_text: str


@dataclass(frozen=True)
class FileEdit:
    """The text edits of one file of the project (all against the text the file has on disk)."""

    path: str
    edits: tuple[TextEdit, ...]


@dataclass(frozen=True)
class ResourceOp:
    """A file operation of a workspace edit: `create`, `rename` (with `new_path`) or `delete`."""

    kind: str
    path: str
    new_path: str = ""


@dataclass(frozen=True)
class WorkspaceEdit:
    """What a server proposes to change: text edits of several files and file operations. Never applied by the language-server layer."""

    files: tuple[FileEdit, ...] = ()
    operations: tuple[ResourceOp, ...] = ()

    def __bool__(self) -> bool:
        """Tell whether the edit changes anything."""
        return bool(self.files or self.operations)

    def paths(self) -> list[str]:
        """Return the files the edit touches, sorted."""
        found = {f.path for f in self.files}
        for op in self.operations:
            found.add(op.path)
            if op.new_path:
                found.add(op.new_path)
        return sorted(found)


@dataclass(frozen=True)
class CodeAction:
    """A fix the server offers; `edit` is what applying it would change (it is never applied here)."""

    title: str
    kind: str
    edit: WorkspaceEdit


@dataclass(frozen=True)
class HierarchyItem:
    """A function, method or class in a call or type hierarchy: `location` is its name, `full` the whole definition."""

    name: str
    kind: str
    detail: str
    location: Location
    full: Range


@dataclass(frozen=True)
class CallEdge:
    """A caller (incoming) or a callee (outgoing) and the places of the calls."""

    item: HierarchyItem
    sites: tuple[Range, ...]


@dataclass(frozen=True)
class CallTree:
    """The calls to or from the things at a place: `roots` are what stands there, `calls` the direct neighbours, `direction` `incoming` or `outgoing`."""

    direction: str
    roots: tuple[HierarchyItem, ...] = ()
    calls: tuple[CallEdge, ...] = ()


@dataclass(frozen=True)
class TypeHierarchy:
    """The classes at a place with their direct base classes and direct subclasses (each class once)."""

    roots: tuple[HierarchyItem, ...] = ()
    supertypes: tuple[HierarchyItem, ...] = ()
    subtypes: tuple[HierarchyItem, ...] = ()


@dataclass(frozen=True)
class InlayHint:
    """A hint the server would show in the text: an inferred type (`kind` `type`) or a parameter name (`parameter`)."""

    position: Position
    label: str
    kind: str = ""


@dataclass(frozen=True)
class SignatureInfo:
    """One signature of a callable."""

    label: str
    documentation: str = ""
    parameters: tuple[str, ...] = ()


@dataclass(frozen=True)
class SignatureHelp:
    """The signatures of the call at a place and which one and which parameter is current."""

    signatures: tuple[SignatureInfo, ...] = ()
    active_signature: int = 0
    active_parameter: int | None = None


@dataclass(frozen=True)
class CompletionItem:
    """A name that fits at a place (members after a dot)."""

    label: str
    kind: str = ""
    detail: str = ""
    documentation: str = ""


@dataclass(frozen=True)
class Answer[T]:
    """The result of an operation: the value, or why the server could not answer (`unavailable`, a sentence for the caller).

    A server that is not installed, did not start, crashed or is switched off after crashing is no exception: the caller gets a value that says so and can go
    on with the checks that do not need the server.
    """

    value: T
    unavailable: str = ""
    degraded: bool = field(default=False, compare=False)
    #: the state of the server when it could not answer (`Cause` of `fachwerk_mcp.lsp.client`: timeout, crashed, switched off, not available); empty when it answered
    cause: str = field(default="", compare=False)

    @property
    def ok(self) -> bool:
        """Tell whether the server answered."""
        return not self.unavailable
