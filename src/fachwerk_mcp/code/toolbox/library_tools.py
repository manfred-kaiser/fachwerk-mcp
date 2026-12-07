# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tool `read_library_source`: read the source of an installed library, so that the agent looks up a foreign API instead of guessing it.

Only the installed packages and the standard library of the interpreter of the project are read (`libs.library_roots`), by folders and files: nothing is imported or run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.code.index import analyse_source
from fachwerk_mcp.code.libs import (
    LIBRARY_SUFFIXES,
    MAX_LIBRARY_BYTES,
    library_label,
    library_roots,
    library_symbols,
    module_file,
)
from fachwerk_mcp.code.toolbox.helpers import ToolError, clip, output_limit, read_window
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

if TYPE_CHECKING:
    from pathlib import Path

#: most files a text search in a package looks at, and most hits it lists
SEARCH_FILES = 600
SEARCH_HITS = 40
HIT_CHARS = 160
LONG_MODULE = 400
#: most definitions of one name shown
SHOWN_DEFINITIONS = 3


def _read(path: Path) -> list[str]:
    """Return the lines of a library file; `ToolError` when it is too large or cannot be read."""
    try:
        if path.stat().st_size > MAX_LIBRARY_BYTES:
            msg = f"{path.name} is too large to read ({path.stat().st_size // 1024} KB); search it with `search`."
            raise ToolError(msg)
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        msg = f"{path.name} cannot be read ({exc.strerror or type(exc).__name__})."
        raise ToolError(msg) from None


def _numbered(lines: list[str], first: int, limit: int) -> list[str]:
    """Return lines as `N: text` from line `first` (from 1), at most `limit` of them."""
    return [
        f"{number}: {text}"
        for number, text in enumerate(lines[first - 1 : first - 1 + limit], first)
    ]


class LibraryTools(ToolboxSurface):
    """The tool that reads installed libraries."""

    def _library_file(self, module: str) -> tuple[Path, str] | None:
        """Return the source file of a module of an installed package or of the standard library and the rest of the name (the symbol in it), None when there is none.

        `requests.get` names the module `requests` and the symbol `get` when `requests.get` is no module of its own.
        """
        folders = library_roots(self.python)
        parts = module.split(".")
        for cut in range(len(parts), 0, -1):
            found = module_file(folders, ".".join(parts[:cut]))
            if found is not None:
                return found, ".".join(parts[cut:])
        return None

    def read_library_source(
        self,
        module: str,
        symbol: str = "",
        search: str = "",
        offset: int = 0,
        limit: int = 0,
        max_chars: int = 0,
    ) -> str:
        """Read the source of an installed library or of the standard library (interpreter of the project): look up a foreign API instead of guessing it.

        Only `module`: the module (long: its outline). With `symbol` the definition, with `search` a text in the module or package. Nothing else is read.

        Args:
            module: dotted module or package (`requests.api`); `requests.get` also works
            symbol: a definition in it (`Session.send`)
            search: text to find (not case sensitive) in the module or all files of the package
            offset: first line when reading a module (negative: from the end)
            limit: number of lines
            max_chars: cut the answer after this many characters

        """
        name = module.strip()
        located = self._library_file(name) if name else None
        if located is None:
            folders = library_roots(self.python)
            where = f" in {len(folders)} library folders" if folders else ""
            msg = f"The module {name or '(none)'} is not installed{where} (or the interpreter of the project is not known). `fachwerk` with the topic `info` names the interpreter."
            raise ToolError(msg)
        path, rest = located
        wanted = (
            (symbol.strip() + ("." + rest if rest and symbol.strip() else ""))
            if symbol.strip()
            else rest
        )
        label = library_label(str(path)) or path.name
        cap = output_limit(max_chars)
        if search:
            return clip(self._library_search(path, search, label), cap)
        if wanted:
            return clip(self._library_symbol(path, wanted, label), cap)
        return clip(self._library_module(path, label, offset, limit), cap)

    @staticmethod
    def _library_module(path: Path, label: str, offset: int, limit: int) -> str:
        """Return a module as numbered lines, or its outline when it is long and no range was asked for."""
        lines = _read(path)
        explicit = offset != 0 or limit > 0
        if len(lines) > LONG_MODULE and not explicit:
            outline = library_symbols(path, label)
            return f"{outline}\n[{len(lines)} lines in total; ask for a `symbol`, or read a range with offset and limit]"
        first, limit = read_window(len(lines), offset, limit)
        rows = _numbered(lines, first, limit)
        last = first + len(rows) - 1
        more = (
            f"\n[{len(lines)} lines in total, shown to line {last}; continue with offset={last + 1}]"
            if last < len(lines)
            else ""
        )
        return f"[library] {label} ({len(lines)} lines):\n" + "\n".join(rows) + more

    @staticmethod
    def _library_symbol(path: Path, wanted: str, label: str) -> str:
        """Return the source of a definition of a library module; `ToolError` with the names that exist when it is not there."""
        lines = _read(path)
        record = analyse_source("\n".join(lines), label)
        matches = [
            s
            for s in record["symbols"]
            if s["q"] == wanted or s["q"].endswith("." + wanted)
        ]
        exact = [s for s in matches if s["q"] == wanted]
        found = exact or matches
        if not found:
            names = ", ".join(s["q"] for s in record["symbols"][:30])
            msg = (
                f"{wanted} is not defined in {label}. Definitions: {names or '(none)'}."
            )
            raise ToolError(msg)
        blocks = [
            f"[library] {label}:{s['l']}-{s['e']} {s['q']}\n"
            + "\n".join(_numbered(lines, s["l"], s["e"] - s["l"] + 1))
            for s in found[:SHOWN_DEFINITIONS]
        ]
        extra = (
            f"\n[{len(found) - SHOWN_DEFINITIONS} more definitions of this name]"
            if len(found) > SHOWN_DEFINITIONS
            else ""
        )
        return "\n\n".join(blocks) + extra

    def _library_search(self, path: Path, text: str, label: str) -> str:
        """Search a text in a module or in all the Python files of a package (never leaving the library folders)."""
        wanted = text.lower()
        roots = [folder.resolve() for folder in library_roots(self.python)]
        scope = path.parent if path.name in {"__init__.py", "__init__.pyi"} else path
        files = sorted(scope.rglob("*")) if scope.is_dir() else [scope]
        hits: list[str] = []
        looked = 0
        for file in files:
            if file.suffix not in LIBRARY_SUFFIXES or not file.is_file():
                continue
            real = file.resolve()
            if not any(real.is_relative_to(root) for root in roots):
                continue
            looked += 1
            if looked > SEARCH_FILES:
                break
            try:
                if real.stat().st_size > MAX_LIBRARY_BYTES:
                    continue
                rows = real.read_text(encoding="utf-8", errors="replace").split("\n")
            except OSError:
                continue
            name = library_label(str(file)) or file.name
            hits.extend(
                f"{name}:{number}: {row.strip()[:HIT_CHARS]}"
                for number, row in enumerate(rows, 1)
                if wanted in row.lower()
            )
            if len(hits) > SEARCH_HITS * 3:
                break
        if not hits:
            return f"No match for {text!r} in {label} ({looked} files looked at)."
        shown = hits[:SEARCH_HITS]
        rest = (
            f"\n[{len(hits) - len(shown)} more hits; narrow the search or name a module]"
            if len(hits) > len(shown)
            else ""
        )
        return f"{len(hits)} hits for {text!r} in {label}:\n" + "\n".join(shown) + rest
