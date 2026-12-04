# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Queries of the symbol tools that need nothing from the toolbox: name patterns of `find_symbol` and the pages of `outline`.

The functions work on the records of the index (`index.py`) and return text or lists, so that the toolbox only has to bind them to its tools.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path
    from typing import Any

    from fachwerk_mcp.code.index import Record

KINDS = ("class", "function", "method", "variable", "type")
OUTLINE_RESERVE = 220
VARIABLES_SHOWN = 12
SPAN_TEXT = re.compile(r"(\d*)-(\d*)")


@dataclass(frozen=True)
class NamePattern:
    """A name pattern of `find_symbol`: the parts of the name path, absolute or a suffix, and the ordinal of a name that is defined more than once (0 = all)."""

    parts: tuple[str, ...]
    absolute: bool = False
    ordinal: int = 0


def parse_pattern(text: str) -> NamePattern:
    """Parse `name`, `Class.method`, `Class/method` (suffix of the name path), `/Class/method` (the whole path), `name#2` (the second of the same name) and `name[1]` (counted from 0)."""
    wanted = text.strip()
    absolute = wanted.startswith("/")
    ordinal = 0
    if match := re.search(r"#(\d+)$", wanted):
        ordinal = int(match.group(1))
    elif match := re.search(r"\[(\d+)\]$", wanted):
        ordinal = int(match.group(1)) + 1
    if match:
        wanted = wanted[: match.start()]
    parts = tuple(part for part in re.split(r"[/.]", wanted) if part)
    return NamePattern(parts, absolute, ordinal)


def parse_kinds(text: str) -> tuple[set[str], set[str]]:
    """Split `class,method` or `!variable,!type` into the kinds to include and to exclude; an unknown kind is a `ValueError` that names the valid ones."""
    include: set[str] = set()
    exclude: set[str] = set()
    for item in re.split(r"[\s,]+", text.strip()):
        if not item:
            continue
        negative = item.startswith(("!", "-"))
        kind = item.lstrip("!-").lower()
        if kind not in KINDS:
            msg = f"Unknown kind “{item}”. Allowed: {', '.join(KINDS)}; separate several with commas, a leading ! excludes."
            raise ValueError(msg)
        (exclude if negative else include).add(kind)
    return include, exclude


def match_symbols(
    symbols: Iterable[tuple[str, Record]],
    pattern: NamePattern,
    *,
    kinds: tuple[set[str], set[str]],
    substring: bool,
    is_test: Callable[[str], bool],
) -> list[tuple[int, str, Record]]:
    """Return `(rank, file, symbol)` of the symbols that match the pattern, best first.

    Rank 0 is an exact match of the whole pattern, 1 a match of the last part as a part of a name; tests rank after the code (+2). Variables match only by their whole name unless the kinds name them (a substring search would list every constant).
    """
    include, exclude = kinds
    wanted = pattern.parts
    if not wanted:
        return []
    hits: list[tuple[int, str, Record]] = []
    for rel, sym in symbols:
        kind = sym["k"]
        if (include and kind not in include) or kind in exclude:
            continue
        path = sym["q"].split(".")
        if pattern.absolute:
            if len(path) != len(wanted) or path[:-1] != list(wanted[:-1]):
                continue
        elif len(path) < len(wanted) or path[len(path) - len(wanted) : -1] != list(
            wanted[:-1],
        ):
            continue
        last = wanted[-1]
        if path[-1] == last:
            rank = 0
        elif (
            substring
            and last.lower() in path[-1].lower()
            and (kind not in {"variable", "type"} or "variable" in include)
        ):
            rank = 1
        else:
            continue
        hits.append((rank + (2 if is_test(rel) else 0), rel, sym))
    if pattern.ordinal:
        hits = [hit for hit in hits if _ordinal_of(hit, hits) == pattern.ordinal]
    hits.sort(key=lambda item: (item[0], item[1], item[2]["l"]))
    return hits


def _ordinal_of(
    hit: tuple[int, str, Record],
    hits: list[tuple[int, str, Record]],
) -> int:
    """Return the place (from 1) of a hit among the hits of the same file with the same qualified name, by line."""
    same = sorted(
        h[2]["l"] for h in hits if h[1] == hit[1] and h[2]["q"] == hit[2]["q"]
    )
    return same.index(hit[2]["l"]) + 1


def source_lines(text: str) -> list[str]:
    """Split a source text into lines the way `ast` counts them (line feed, carriage return, both): `str.splitlines` also breaks at form feeds and `U+2028`, which shifts every later line number of a file that has one."""
    lines = re.split(r"\r\n|\r|\n", text)
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def symbol_line(rel: str, sym: Record) -> str:
    """Return the row of a symbol for `find_symbol`: `path:from-to kind name(signature)  # doc`."""
    doc = f"  # {sym['doc']}" if sym["doc"] else ""
    return f"{rel}:{sym['l']}-{sym['e']} {sym['k']} {sym['q']}{sym['s']}{doc}"


def children_of(record: Record, sym: Record, depth: int) -> list[Record]:
    """Return the members of a definition down to `depth` levels (by the qualified name), by line, variables included."""
    prefix = sym["q"] + "."
    base = sym["q"].count(".")
    return sorted(
        (
            s
            for s in [*record["symbols"], *record.get("variables", [])]
            if s["q"].startswith(prefix) and s["q"].count(".") - base <= depth
        ),
        key=lambda s: (s["l"], s["q"]),
    )


def split_scope(path: str) -> tuple[str, str]:
    """Split `path.py:Class` or `path.py:100-300` into the path and what follows the colon (an empty string without one)."""
    match = re.fullmatch(r"(.+?\.pyi?):(.+)", path.strip())
    return (match.group(1), match.group(2).strip()) if match else (path.strip(), "")


def parse_span(text: str) -> tuple[int, int] | None:
    """Return (first, last) of `100-300`, `100-` or `-300` (0 for an open end), or None when the text is not a span of lines."""
    match = SPAN_TEXT.fullmatch(text)
    if match is None or not (match.group(1) or match.group(2)):
        return None
    return int(match.group(1) or 0), int(match.group(2) or 0)


def variable_row(variables: list[Record], indent: str) -> str:
    """Return the line `Variables: A (L3), B (L4) ...` for the variables of one container (empty when there are none)."""
    if not variables:
        return ""
    shown = ", ".join(f"{v['n']} (L{v['l']})" for v in variables[:VARIABLES_SHOWN])
    more = (
        f" and {len(variables) - VARIABLES_SHOWN} more"
        if len(variables) > VARIABLES_SHOWN
        else ""
    )
    return f"{indent}Variables: {shown}{more}"


def outline_rows(
    record: Record,
    *,
    scope: str = "",
    depth: int = -1,
    first: int = 0,
    last: int = 0,
) -> list[tuple[int, str]]:
    """Return the rows of an outline as `(line, text)`: definitions with line range and signature, the variables of a container in one row.

    `scope` limits the rows to a definition and its members; `depth` counts the levels below the top (or the scope, 0 = only that level; -1 = all); `first` and `last` keep the definitions that start in a range of lines.
    """
    symbols = sorted(record["symbols"], key=lambda s: (s["l"], s["q"]))
    base = 0
    if scope:
        symbols = [
            s for s in symbols if s["q"] == scope or s["q"].startswith(scope + ".")
        ]
        base = scope.count(".")
    if depth >= 0:
        symbols = [s for s in symbols if s["q"].count(".") - base <= depth]
    if first or last:
        symbols = [
            s for s in symbols if s["l"] >= first and (not last or s["l"] <= last)
        ]
    by_container: dict[str, list[Record]] = {}
    for variable in record.get("variables", []):
        container = variable["q"].rpartition(".")[0]
        by_container.setdefault(container, []).append(variable)
    rows: list[tuple[int, str]] = []
    if not scope and not first and by_container.get(""):
        rows.append((0, variable_row(by_container[""], "")))
    for symbol in symbols:
        level = symbol["q"].count(".") - base
        indent = "  " * level
        doc = f"  # {symbol['doc']}" if symbol["doc"] else ""
        rows.append(
            (
                symbol["l"],
                f"{indent}L{symbol['l']}-{symbol['e']} {symbol['k']} {symbol['n']}{symbol['s']}{doc}",
            ),
        )
        own = by_container.get(symbol["q"])
        if own and symbol["k"] == "class":
            rows.append((symbol["l"], variable_row(own, indent + "  ")))
    return rows


def page(rows: list[tuple[int, str]], head: list[str], rel: str, limit: int) -> str:
    """Join the head and the rows up to `limit` characters; when the rows are longer, cut between two rows and name the call that goes on (`outline path.py:N-`)."""
    lines = list(head)
    used = sum(len(line) + 1 for line in lines)
    for shown, (line_number, text) in enumerate(rows):
        used += len(text) + 1
        if used > limit - OUTLINE_RESERVE and shown:
            lines.append(
                f"[Outline cut off after {shown} of {len(rows)} rows, {len(rows) - shown} more. "
                f"Continue with outline {rel}:{max(line_number, 1)}- ; the top level with depth=0, one class with outline {rel}:ClassName.]",
            )
            break
        lines.append(text)
    return "\n".join(lines)


TEST_FILE = re.compile(r"(test_.*|.*_test|tests|conftest)\.py")


def split_tests(paths: Iterable[str]) -> tuple[list[str], int]:
    """Return the test files by their names (`test_*.py`, `*_test.py`, `tests.py`, `conftest.py`) and the number of the other files in or named after tests (helpers, `__init__.py`)."""
    named: list[str] = []
    other = 0
    for rel in paths:
        if TEST_FILE.fullmatch(rel.rsplit("/", 1)[-1]):
            named.append(rel)
        else:
            other += 1
    return named, other


def _requirement_files(data: dict[str, Any]) -> list[str]:
    """Return the files a pyproject names for its dependencies (setuptools `dynamic`, hatch `requirements_txt`), in the order of the file."""
    tool = data.get("tool", {})
    names: list[str] = []
    dynamic = tool.get("setuptools", {}).get("dynamic", {}).get("dependencies", {})
    files = dynamic.get("file", []) if isinstance(dynamic, dict) else []
    names += (
        [files] if isinstance(files, str) else [f for f in files if isinstance(f, str)]
    )
    hook = (
        tool.get("hatch", {})
        .get("metadata", {})
        .get("hooks", {})
        .get("requirements_txt", {})
    )
    if isinstance(hook, dict):
        names += [f for f in hook.get("files", []) if isinstance(f, str)]
    return names


def count_dependencies(root: Path, data: dict[str, Any]) -> str:
    """Return `N dependencies` for a pyproject, counting dynamic ones (setuptools `dynamic`, hatch `requirements_txt`) from their files and naming where they come from."""
    project = data.get("project", {})
    listed = project.get("dependencies", [])
    count = len(listed) if isinstance(listed, list) else 0
    sources: list[str] = []
    dynamic = "dependencies" in project.get("dynamic", [])
    if dynamic and not _requirement_files(data):
        return "dependencies dynamic (source not recognized)"
    if dynamic or not listed:
        for name in _requirement_files(data):
            try:
                text = (root / name).read_text(encoding="utf-8")
            except (OSError, ValueError):
                sources.append(f"{name} missing")
                continue
            count += sum(
                1
                for line in text.splitlines()
                if line.split("#", 1)[0].strip() and not line.strip().startswith("-")
            )
            sources.append(name)
    return f"{count} dependencies" + (
        f" (dynamic from {', '.join(sources)})" if sources else ""
    )
