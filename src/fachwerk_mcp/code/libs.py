# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Helpers of the language-server tools: places in installed packages, a position given by a regular expression or by a definition, the files of installed packages.

Nothing here starts a program of the project: installed packages are found by folders and files only.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.code.gate_verdict import Verdict
from fachwerk_mcp.code.index import analyse_source
from fachwerk_mcp.code.search import outline_rows
from fachwerk_mcp.lsp.models import Position
from fachwerk_mcp.lsp.process import group_rss_kb

if TYPE_CHECKING:
    from collections.abc import Iterable

    from fachwerk_mcp.code.findings import Finding
    from fachwerk_mcp.code.index import Record
    from fachwerk_mcp.lsp.client import LspClient
    from fachwerk_mcp.lsp.models import Location

#: where a language server finds packages: `(site|dist)-packages`, the stubs it brings (typeshed, also the copy that ty unpacks into its cache), the standard library on disk
LIBRARY_PATHS = (
    re.compile(r"/(?:site|dist)-packages/(?P<rest>.+)$"),
    re.compile(r"/vendored/typeshed/[^/]+/(?:stdlib|stubs/[^/]+)/(?P<rest>.+)$"),
    re.compile(r"/typeshed-fallback/(?:stdlib|stubs/[^/]+)/(?P<rest>.+)$"),
    re.compile(r"/lib(?:64)?/python3[\d.]*/(?P<rest>[^/].+)$"),
)
LIBRARY_SUFFIXES = (".py", ".pyi")
MIN_CENTRE = 3
MAX_PLACES = 30
MAX_LIBRARY_BYTES = 2_000_000
LINE_CHARS = 110
SEVERITIES = ("hint", "information", "warning", "error")
MODULE_LEVEL = "(module level)"


def library_label(path: str) -> str | None:
    """Return the short name of a file of an installed package or of the standard library (`requests/api.py`), None for any other place."""
    if not path.endswith(LIBRARY_SUFFIXES):
        return None
    for pattern in LIBRARY_PATHS:
        found = pattern.search(path.replace(os.sep, "/"))
        if found:
            return found.group("rest")
    return None


def outside_places(
    locations: Iterable[Location],
) -> list[tuple[str, int, int, str]]:
    """Return `(label, line, column, path)` of the places that lie in installed packages (lines and columns from 1); other places outside the project are left out.

    `locations` come from the operations of the language-server layer asked with `include_external`; such a place has an absolute path and `external` set.
    """
    found: list[tuple[str, int, int, str]] = []
    for place in locations:
        label = library_label(place.path) if place.external else None
        if label is not None:
            found.append((label, place.line, place.column, place.path))
    return found


def library_line(path: str, line: int) -> str:
    """Return one line (without indentation) of a file of an installed package, empty when it cannot be read; only files that `library_label` recognizes are read."""
    if library_label(path) is None:
        return ""
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as handle:
            for number, text in enumerate(handle, 1):
                if number == line:
                    return text.strip()[:LINE_CHARS]
    except OSError:
        return ""
    return ""


def position_at(line: int, column: int, name: str) -> Position:
    """Return the position inside a name that starts at `column` (from 0) of a line (from 1): the middle of a long name (the position of the language-server layer is 1-based)."""
    return Position(
        line, column + 1 + (len(name) // 2 if len(name) > MIN_CENTRE else 0)
    )


def regex_spot(text: str, pattern: str, line: int = 0) -> tuple[int, int, str, int]:
    """Return `(line, column, name, count)` of the first match of a regular expression with exactly one group: the group is the place to ask about (lines from 1, column from 0). `line` limits the search to that line."""
    try:
        regex = re.compile(pattern, re.MULTILINE)
    except re.error as exc:
        msg = f"Invalid regular expression: {exc}"
        raise ValueError(msg) from None
    if regex.groups != 1:
        msg = "The regular expression needs exactly one group (...), it marks the name."
        raise ValueError(msg)
    rows = text.split("\n")
    if line:
        if not 1 <= line <= len(rows):
            msg = f"There is no line {line} (the file has {len(rows)} lines)."
            raise ValueError(msg)
        scope = [(line, rows[line - 1])]
    else:
        scope = list(enumerate(rows, 1))
    first: tuple[int, int, str] | None = None
    count = 0
    for number, row in scope:
        for match in regex.finditer(row):
            if not match.group(1):
                continue
            count += 1
            if first is None:
                first = (number, match.start(1), match.group(1))
    if first is None:
        msg = f"The expression {pattern!r} does not match{f' in line {line}' if line else ''}."
        raise ValueError(msg)
    return (*first, count)


def name_line(rows: list[str], first: int, last: int, name: str) -> tuple[int, int]:
    """Return `(line, column)` of the name in the definition that spans the lines `first` to `last` (from 1): the line after the decorators."""
    word = re.compile(rf"\b{re.escape(name)}\b")
    for number in range(first, min(last, len(rows)) + 1):
        row = rows[number - 1]
        found = word.search(row)
        if found and not row.lstrip().startswith(("@", "#")):
            return number, found.start()
    return first, 0


def site_dirs(python: str) -> list[Path]:
    """Return the folders of installed packages of the environment of an interpreter, found by looking at the folders (the program is not run)."""
    if not python:
        return []
    base = Path(python).absolute().parent.parent
    found = sorted(base.glob("lib/python3*/site-packages")) + sorted(
        base.glob("lib64/python3*/site-packages"),
    )
    windows = base / "Lib" / "site-packages"
    if windows.is_dir():
        found.append(windows)
    return [folder for folder in found if folder.is_dir()]


def module_file(folders: list[Path], dotted: str) -> Path | None:
    """Return the source file of an installed module or package (`requests.api`), without importing it."""
    parts = dotted.strip().split(".")
    if not all(part.isidentifier() for part in parts):
        return None
    for folder in folders:
        base = folder.joinpath(*parts)
        for candidate in (
            base.with_suffix(".py"),
            base / "__init__.py",
            base.with_suffix(".pyi"),
        ):
            if candidate.is_file() and candidate.resolve().is_relative_to(
                folder.resolve(),
            ):
                return candidate
    return None


def library_symbols(path: Path, dotted: str, query: str = "") -> str:
    """Return the definitions of an installed module with line and signature (classes with their methods), the rows that contain `query` when one is given; read from the source, nothing is imported."""
    try:
        size = path.stat().st_size
        if size > MAX_LIBRARY_BYTES:
            return (
                f"{dotted}: the file is too large for an outline ({size // 1024} KB)."
            )
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"{dotted}: cannot be read ({exc.strerror or type(exc).__name__})."
    record = analyse_source(text, dotted)
    rows = [row for _line, row in outline_rows(record, depth=1)]
    if query:
        wanted = query.lower()
        rows = [row for row in rows if wanted in row.lower()]
    label = library_label(str(path)) or path.name
    head = f"[library] {label} ({record['lines']} lines):"
    return "\n".join([head, *rows]) if rows else f"{dotted}: nothing found."


def severity_rank(name: str) -> int:
    """Return the rank of a severity (hint 0 ... error 3); an unknown name counts as hint."""
    return SEVERITIES.index(name) if name in SEVERITIES else 0


def known_severity(name: str) -> str:
    """Return the severity named by the agent in lower case, empty when it is none."""
    wanted = name.strip().lower()
    return wanted if wanted in SEVERITIES else ""


def places_text(rows: list[tuple[str, int, int, str]], shown: int = MAX_PLACES) -> str:
    """Return the places in installed packages as lines `[library] label:line:column source`."""
    lines = [
        f"[library] {label}:{line}:{col} {library_line(path, line)}".rstrip()
        for label, line, col, path in rows[:shown]
    ]
    if len(rows) > shown:
        lines.append(f"[{len(rows) - shown} more]")
    return "\n".join(lines)


def server_state(client: LspClient) -> str:
    """Return the state of a language server in one line: running (process, memory, open documents) or not (switched off after crashes, with the reason), how often it crashed, how long ago it was used."""
    crashes = f", {client.crash_count} crashes" if client.crash_count else ""
    idle = f", last used {int(client.clock() - client.last_use)} s ago"
    if client.degraded:
        return f"switched off ({client.degraded_reason or 'it crashed repeatedly'}){crashes}{idle}"
    process = client.process
    if not client.live or process is None or process.proc is None:
        return f"not running{crashes}{idle}"
    pid = process.proc.pid
    memory = f", {group_rss_kb(pid) // 1024} MB" if pid else ""
    return f"running (PID {pid}{memory}, {len(client.open_documents)} open documents{crashes}{idle})"


def innermost(symbols: list[Record], line: int) -> Record | None:
    """Return the smallest definition that contains a line, None at module level."""
    inside = [s for s in symbols if s["l"] <= line <= s["e"]]
    return min(inside, key=lambda s: s["e"] - s["l"]) if inside else None


def count_text(findings: list[Finding]) -> str:
    """Return `2 errors, 1 warning` for a list of findings."""
    errors = sum(f.severity == "error" for f in findings)
    others = len(findings) - errors
    parts = []
    if errors:
        parts.append(f"{errors} {'error' if errors == 1 else 'errors'}")
    if others:
        parts.append(f"{others} {'warning' if others == 1 else 'warnings'}")
    return ", ".join(parts)


def group_report(
    rel: str,
    text: str,
    findings: list[Finding],
    symbols: list[Record],
    *,
    limit: int,
    tool: str,
) -> list[str]:
    """Return the findings of a file grouped by the definition that holds them: a heading per definition with its lines and counts, then the findings; at most `limit` findings are shown, the rest is counted by definition."""
    ordered = sorted(findings, key=lambda f: (f.line, f.col))
    groups: dict[str, tuple[str, list[Finding]]] = {}
    for finding in ordered[:limit]:
        symbol = innermost(symbols, finding.line)
        name = symbol["q"] if symbol else MODULE_LEVEL
        span = (
            f"lines {symbol['l']}-{symbol['e']}" if symbol else "outside of definitions"
        )
        groups.setdefault(name, (span, []))[1].append(finding)
    lines: list[str] = []
    for name, (span, items) in groups.items():
        lines.append(f"{name} ({span}): {count_text(items)}")
        lines.extend(
            Verdict(text, rel, findings=items).finding_lines(
                text,
                len(items),
                tool=tool,
            ),
        )
    rest = ordered[limit:]
    if rest:
        where: dict[str, int] = {}
        for finding in rest:
            symbol = innermost(symbols, finding.line)
            key = symbol["q"] if symbol else MODULE_LEVEL
            where[key] = where.get(key, 0) + 1
        top = ", ".join(f"{name} ({n}x)" for name, n in list(where.items())[:5])
        lines.append(
            f"(+{len(rest)} more findings in: {top}; `{tool}` with all_findings=true shows all)",
        )
    return lines


def stdlib_dirs(python: str) -> list[Path]:
    """Return the folders of the standard library of an interpreter (`lib/python3.x`), found by looking at the folders: the base interpreter of a virtual environment (`pyvenv.cfg`) and the prefix itself."""
    if not python:
        return []
    base = Path(python).absolute().parent.parent
    prefixes = [base]
    config = base / "pyvenv.cfg"
    try:
        for row in config.read_text(encoding="utf-8").splitlines():
            key, _, value = row.partition("=")
            if key.strip() == "home" and value.strip():
                prefixes.insert(0, Path(value.strip()).parent)
    except OSError:
        pass
    found: list[Path] = []
    for prefix in prefixes:
        for pattern in ("lib/python3.*", "lib64/python3.*"):
            found.extend(
                folder
                for folder in sorted(prefix.glob(pattern))
                if folder.is_dir() and re.fullmatch(r"python3\.\d+", folder.name)
            )
    return list(dict.fromkeys(found))


def library_roots(python: str) -> list[Path]:
    """Return the folders whose source `read_library_source` may read: the installed packages and the standard library of the interpreter of the project (nothing else)."""
    return list(dict.fromkeys([*site_dirs(python), *stdlib_dirs(python)]))
