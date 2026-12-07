# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The target of a tool, resolved against the project: which file, folder, definition or library it names.

`fachwerk_mcp.code.selector` reads the text; this mixin asks the project what it names and says so when that is unclear. A bare word may be a file, a folder or a name, and a name may be defined in several places: a read tool takes every match, a write tool refuses and offers the matches as targets.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from fachwerk_mcp.code import selector
from fachwerk_mcp.code.responses import MAX_CANDIDATES, next_targets
from fachwerk_mcp.code.search import parse_pattern
from fachwerk_mcp.code.toolbox.base import ToolboxBase
from fachwerk_mcp.code.toolbox.helpers import ToolError

if TYPE_CHECKING:
    from fachwerk_mcp.code.index import Record

PROJECT: Final = "project"
FILE: Final = "file"
FOLDER: Final = "folder"
SYMBOL: Final = "symbol"
LINES: Final = "lines"
PACKAGE: Final = "package"


@dataclass(frozen=True)
class Resolved:
    """What a target names in the project."""

    kind: str
    #: the file or folder, relative to the project root (kinds `file`, `folder`, `lines`; the file of a `symbol`)
    rel: str = ""
    #: kind `symbol`: the file and the index record of every match, in source order
    matches: tuple[tuple[str, Record], ...] = ()
    #: kind `lines`: the span (0 is an open end)
    first: int = 0
    last: int = 0
    #: kind `package`: the module and the name path of the symbol in it
    module: str = ""
    parts: tuple[str, ...] = ()


class Targets(ToolboxBase):  # pylint: disable=too-few-public-methods
    """Resolve the target of a tool against the project."""

    def resolve_target(
        self,
        target: str,
        *,
        write: bool = False,
        twins_ok: bool = False,
    ) -> Resolved:
        """Return what `target` names; `ToolError` when it names nothing, or, with `write`, when it names several definitions (`twins_ok`: unless they are all the same name in one file, like a property and its setter)."""
        try:
            parsed = selector.parse(target)
        except selector.SelectorError as error:
            raise ToolError(str(error)) from None
        if parsed.kind == selector.EMPTY:
            return Resolved(PROJECT)
        if parsed.kind == selector.PACKAGE:
            return Resolved(PACKAGE, module=parsed.module, parts=parsed.parts)
        if parsed.kind == selector.PATH:
            return self._resolve_path(parsed.path)
        if parsed.kind == selector.LINES:
            rel = self._hinted_file(parsed.path)
            return Resolved(LINES, rel=rel, first=parsed.first, last=parsed.last)
        if parsed.kind == selector.SYMBOL:
            rel = self._hinted_file(parsed.path)
            return self._resolve_symbol(rel, parsed, write=write, twins_ok=twins_ok)
        return self._resolve_bare(parsed.text, write=write, twins_ok=twins_ok)

    def _resolve_path(self, name: str) -> Resolved:
        """Return the file or the folder `name`, or refuse when there is none."""
        rel = self.files.rel(name)
        if self.files.is_dir(rel):
            return Resolved(FOLDER, rel=rel)
        if self.files.exists(rel):
            return Resolved(FILE, rel=rel)
        msg = f"There is no file or folder {name} in the project."
        raise ToolError(msg)

    def _resolve_symbol(
        self,
        rel: str,
        parsed: selector.Selector,
        *,
        write: bool,
        twins_ok: bool,
    ) -> Resolved:
        """Return the definition `parsed` names in the file `rel`: the one of that name, or the one with that name path (`headline` for `Article.headline`) when nothing has exactly that name."""
        name = ".".join(parsed.parts)
        record = self.index.refresh(rel)
        pool = [*record["symbols"], *record.get("variables", [])]
        found = [s for s in pool if s["q"] == name] or [
            s for s in pool if s["q"].endswith("." + name)
        ]
        found.sort(key=lambda sym: sym["l"])
        if parsed.ordinal:
            same = [s for s in found if s["q"] == found[0]["q"]] if found else []
            if parsed.ordinal > len(same):
                msg = f"{rel} has {len(same)} definition(s) named {name}, not {parsed.ordinal}."
                raise ToolError(msg)
            found = [same[parsed.ordinal - 1]]
        if not found:
            msg = (
                f"No definition named {name} in {rel}. {self._similar_names(name, rel)}"
            )
            raise ToolError(msg)
        matches = tuple((rel, sym) for sym in found)
        if write and not self._is_one(matches, twins_ok=twins_ok):
            raise ToolError(self._ambiguous(parsed.text, matches))
        return Resolved(SYMBOL, rel=rel, matches=matches)

    def _resolve_bare(
        self, text: str, *, write: bool, twins_ok: bool = False
    ) -> Resolved:
        """Return what a word without a colon names: the file or folder of that name, the one Python file whose path ends with it, or a definition of that name; refuse when it is a path and a name at once."""
        if re.search(r"(#\d+|\[\d+\])$", text):
            msg = f"The number behind {text} needs a path: write path:name#n, for example pkg/models.py:Article.headline#2."
            raise ToolError(msg)
        place = self._place_named(text)
        names = self._definitions_named(text)
        if place is not None and names:
            both = [place.rel, *(row[0] for row in self._selectors(names))]
            msg = f"{text} is a path and a definition at once. {next_targets(both)}"
            raise ToolError(msg)
        if place is not None:
            return place
        if not names:
            msg = f"No file, folder or definition named {text}. {self._similar_names(text.strip('/'), '')}"
            raise ToolError(msg)
        if write and not self._is_one(tuple(names), twins_ok=twins_ok):
            raise ToolError(self._ambiguous(text, tuple(names)))
        return Resolved(SYMBOL, rel=names[0][0], matches=tuple(names))

    def _place_named(self, text: str) -> Resolved | None:
        """Return the file or folder `text` names (a Python file may be given by the end of its path), None when there is none."""
        try:
            rel = self.files.rel(text)
        except ToolError:
            rel = ""
        if rel and self.files.is_dir(rel):
            return Resolved(FOLDER, rel=rel)
        if rel and self.files.exists(rel):
            return Resolved(FILE, rel=rel)
        if text.endswith("/"):
            msg = f"There is no folder {text} in the project."
            raise ToolError(msg)
        if re.search(r"\.pyi?$", text):
            return Resolved(FILE, rel=self._hinted_file(text))
        return None

    @staticmethod
    def _is_one(matches: tuple[tuple[str, Record], ...], *, twins_ok: bool) -> bool:
        """Tell whether the matches are one definition for a write: a single match, or with `twins_ok` several of the same name in one file."""
        if len(matches) <= 1:
            return True
        return twins_ok and len({(rel, sym["q"]) for rel, sym in matches}) == 1

    def _definitions_named(self, text: str) -> list[tuple[str, Record]]:
        """Return the file and the record of every definition or variable of the project that `text` names: the exact name path, the last name when `text` has no dot, or the end of a name path."""
        name = ".".join(parse_pattern(text).parts) or text
        found = [
            (rel, sym)
            for rel, sym in self.index.symbols(variables=True)
            if sym["q"] == name
            or ("." not in name and sym["n"] == name)
            or sym["q"].endswith("." + name)
        ]
        return sorted(found, key=lambda item: (item[0], item[1]["l"]))

    def _selectors(self, matches: list[tuple[str, Record]]) -> list[tuple[str, str]]:
        """Return a target and a description (line and decorator) for each match; `#n` is added where a file has the name more than once."""
        totals = Counter((rel, sym["q"]) for rel, sym in matches)
        seen: Counter[tuple[str, str]] = Counter()
        rows = []
        for rel, sym in matches:
            key = (rel, sym["q"])
            seen[key] += 1
            target = f"{rel}:{sym['q']}" + (f"#{seen[key]}" if totals[key] > 1 else "")
            first = self._line_of(rel, sym["l"])
            decorator = f", {first}" if first.startswith("@") else ""
            rows.append((target, f"{target} (line {sym['l']}{decorator})"))
        return rows

    def _line_of(self, rel: str, number: int) -> str:
        """Return the text of one line of a file (empty when it cannot be read): the first line of a definition is its first decorator."""
        try:
            lines = self.files.read(rel).splitlines()
        except ToolError:
            return ""
        return lines[number - 1].strip() if 0 < number <= len(lines) else ""

    def _ambiguous(self, text: str, matches: tuple[tuple[str, Record], ...]) -> str:
        """Return the refusal for a name that several definitions have: each as a target with its line and decorator, then the `Next:` line."""
        rows = self._selectors(list(matches))
        shown = "; ".join(row[1] for row in rows[:MAX_CANDIDATES])
        more = (
            f" (+{len(rows) - MAX_CANDIDATES} more)"
            if len(rows) > MAX_CANDIDATES
            else ""
        )
        return f"{text} is ambiguous ({len(rows)} matches): {shown}{more}. Nothing was written.\n{next_targets([row[0] for row in rows])}"
