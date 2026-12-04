# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The pieces of the search and read tools: matching with context, only in code, over several lines, and output that shrinks in steps instead of being cut.

`grep` finds the hits per file (`find_hits`) and shows them grouped by the definition they are in (`render`); when the text is longer than the limit of the call it is rendered again with less (first no context, then fewer hits per file and definition) and says so, so the answer is never empty and never cut in the middle of a hit.
The module works on texts and index records; it needs nothing from the toolbox.
"""

from __future__ import annotations

import fnmatch
import functools
import io
import re
import tokenize
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from fachwerk_mcp.code.index import Record

LINE_CHARS = 180
MAX_MULTILINE_HITS = 200
MAX_HIT_LINES = 12
TEXT_TOKENS = {
    tokenize.COMMENT,
    tokenize.STRING,
    getattr(tokenize, "FSTRING_MIDDLE", -1),
}
WHOLE_LINE = 1_000_000
SKIPPED_SHOWN = 25


@dataclass
class FileHits:
    """The hits of one file: its lines and the hits as `(first line, last line)` from 1."""

    lines: list[str]
    hits: list[tuple[int, int]]


@dataclass(frozen=True)
class Caps:
    """How much one rendering shows: lines of context before and after a hit, hits per definition and file, hits in all."""

    before: int
    after: int
    per_definition: int
    per_file: int
    total: int


def split_globs(text: str) -> list[str]:
    """Split `*.py, *.html` into patterns (an empty text is every file)."""
    return [part for part in re.split(r"\s*,\s*", text.strip()) if part]


@functools.lru_cache(maxsize=256)
def _path_glob(pattern: str) -> re.Pattern[str]:
    """Return the regular expression of a glob for a relative POSIX path: `*` and `?` stay within one folder, `**/` stands for any number of folders (also none), `[...]` is a character class."""
    pattern = pattern.removeprefix("./")
    out: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if pattern.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            out.append(".*")
            index += 2
        elif char == "*":
            out.append("[^/]*")
            index += 1
        elif char == "?":
            out.append("[^/]")
            index += 1
        elif char == "[" and (close := pattern.find("]", index + 2)) > 0:
            body = pattern[index + 1 : close]
            body = "^" + body[1:] if body.startswith("!") else body
            out.append(f"[{body.replace(chr(92), chr(92) * 2)}]")
            index = close + 1
        else:
            out.append(re.escape(char))
            index += 1
    return re.compile("".join(out), re.DOTALL)


def glob_matches(rel: str, patterns: list[str]) -> bool:
    """Tell whether a file matches one of the patterns: a pattern with a slash (`docs/*.md`, `**/test_*.py`) is matched against the whole relative path, one without (`*.py`) against the file name."""
    name = rel.rsplit("/", 1)[-1]
    return any(
        (
            _path_glob(p).fullmatch(rel) is not None
            if "/" in p
            else fnmatch.fnmatch(name, p)
        )
        for p in patterns
    )


def non_code_spans(text: str) -> dict[int, list[tuple[int, int]]]:
    """Return per line (from 1) the column ranges that are a comment or the text of a string (docstrings and the text parts of f-strings included); empty when the file cannot be tokenized."""
    spans: dict[int, list[tuple[int, int]]] = {}
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type not in TEXT_TOKENS:
                continue
            (first, start), (last, end) = token.start, token.end
            if first == last:
                spans.setdefault(first, []).append((start, end))
                continue
            spans.setdefault(first, []).append((start, WHOLE_LINE))
            for line in range(first + 1, last):
                spans.setdefault(line, []).append((0, WHOLE_LINE))
            spans.setdefault(last, []).append((0, end))
    except (tokenize.TokenError, SyntaxError):
        return {}
    return spans


def _in_text(spans: dict[int, list[tuple[int, int]]], line: int, column: int) -> bool:
    """Tell whether a position lies in a comment or a string."""
    return any(start <= column < end for start, end in spans.get(line, []))


def find_hits(
    lines: list[str],
    regex: re.Pattern[str],
    *,
    multiline: bool = False,
    only_code: bool = False,
) -> list[tuple[int, int]]:
    """Return the hits of a pattern as `(first line, last line)`: one per line, or one per match over several lines with `multiline` (the pattern was compiled with `re.DOTALL`); with `only_code` hits in comments and strings do not count."""
    text = "\n".join(lines)
    spans = non_code_spans(text) if only_code else {}
    hits: list[tuple[int, int]] = []
    if multiline:
        for match in regex.finditer(text):
            first = text.count("\n", 0, match.start()) + 1
            column = match.start() - (text.rfind("\n", 0, match.start()) + 1)
            if only_code and _in_text(spans, first, column):
                continue
            last = first + text.count(
                "\n", match.start(), max(match.end() - 1, match.start())
            )
            hits.append((first, last))
            if len(hits) >= MAX_MULTILINE_HITS:
                break
        return hits
    for number, line in enumerate(lines, start=1):
        for match in regex.finditer(line):
            if not only_code or not _in_text(spans, number, match.start()):
                hits.append((number, number))
                break
    return hits


def shorten(line: str) -> str:
    """Cut a long line and mark the cut, so that a cut line does not look complete."""
    if len(line) <= LINE_CHARS:
        return line
    return f"{line[:LINE_CHARS]}… [+{len(line) - LINE_CHARS} characters]"


def _owner(symbols: list[Record], number: int) -> Record | None:
    """Return the innermost definition around a line."""
    inside = [s for s in symbols if s["l"] <= number <= s["e"]]
    return min(inside, key=lambda s: s["e"] - s["l"]) if inside else None


def _group_by_owner(
    symbols: list[Record], hits: list[tuple[int, int]]
) -> list[tuple[str, list[tuple[int, int]]]]:
    """Group the hits by the definition they are in; return `(title of the definition, its hits)` ordered by the first line of the definition."""
    groups: dict[str, list[tuple[int, int]]] = {}
    titles: dict[str, tuple[int, str]] = {}
    for hit in hits:
        owner = _owner(symbols, hit[0])
        key = owner["q"] if owner else ""
        groups.setdefault(key, []).append(hit)
        titles[key] = (
            owner["l"] if owner else 0,
            (
                f"{owner['q']} {owner['k']} L{owner['l']}-{owner['e']}"
                if owner
                else ("(module level)" if symbols else "")
            ),
        )
    return [
        (titles[key][1], groups[key])
        for key in sorted(groups, key=lambda k: titles[k][0])
    ]


def render(
    found: dict[str, FileHits],
    order: list[str],
    symbols_of: Callable[[str], list[Record]],
    caps: Caps,
) -> str:
    """Show the hits of the files in the given order, grouped by the definition they are in, with the context and the caps of one rendering."""
    total = sum(len(h.hits) for h in found.values())
    out = [f"{total} hits in {len(found)} files"]
    shown_total = 0
    skipped: list[tuple[str, int]] = []
    for rel in order:
        data = found[rel]
        if shown_total >= caps.total:
            skipped.append((rel, len(data.hits)))
            continue
        out.append(f"== {rel} ({len(data.hits)} hits)")
        shown_in_file = 0
        for title, group in _group_by_owner(symbols_of(rel), data.hits):
            room = min(caps.per_file - shown_in_file, caps.total - shown_total)
            if room <= 0:
                break
            picked = group[: min(caps.per_definition, room)]
            if title:
                out.append(f"  in {title}")
            out.extend(_show(data.lines, picked, caps))
            shown_in_file += len(picked)
            shown_total += len(picked)
            if len(group) > len(picked):
                out.append(f"    (+{len(group) - len(picked)} more in this definition)")
        if len(data.hits) > shown_in_file:
            out.append(
                f"  (+{len(data.hits) - shown_in_file} more hits in this file; narrow down with a more specific pattern or max_chars)",
            )
    if skipped:
        out.append(
            "Not shown (narrow down): "
            + ", ".join(f"{rel} ({count})" for rel, count in skipped[:SKIPPED_SHOWN])
            + (" ..." if len(skipped) > SKIPPED_SHOWN else ""),
        )
    return "\n".join(out)


def _show(lines: list[str], hits: list[tuple[int, int]], caps: Caps) -> list[str]:
    """Show hits with their context; overlapping windows are merged, as `grep -C` does."""
    marked: set[int] = set()
    ranges: list[list[int]] = []
    for first, last in hits:
        end = min(last, first + MAX_HIT_LINES - 1)
        marked.update(range(first, end + 1))
        low, high = max(first - caps.before, 1), min(end + caps.after, len(lines))
        if ranges and low <= ranges[-1][1] + 1:
            ranges[-1][1] = max(ranges[-1][1], high)
        else:
            ranges.append([low, high])
    rows: list[str] = []
    for index, (low, high) in enumerate(ranges):
        if (caps.before or caps.after) and index:
            rows.append("    --")
        rows.extend(
            f"    {n}{':' if n in marked else '-'} {shorten(lines[n - 1])}"
            for n in range(low, high + 1)
        )
    return rows


def graded(
    found: dict[str, FileHits],
    order: list[str],
    symbols_of: Callable[[str], list[Record]],
    limit: int,
    context: tuple[int, int],
) -> str:
    """Render the hits so that they fit `limit` characters: first as asked, then without context, then with fewer hits per file; the note says what was left out and how to get more. The answer is never empty."""
    scale = max(limit // 8000, 1)
    steps = [
        Caps(context[0], context[1], 4 * scale, 10 * scale, 40 * scale),
        Caps(0, 0, 4 * scale, 10 * scale, 40 * scale),
        Caps(0, 0, 2 * scale, 5 * scale, 25 * scale),
        Caps(0, 0, 1, 3, 12),
    ]
    if context == (0, 0):
        steps.pop(1)
    text = ""
    for number, caps in enumerate(steps):
        text = render(found, order, symbols_of, caps)
        if len(text) <= limit:
            if number and not (context == (0, 0) and number == 0):
                text += "\n[Output reduced (less context and fewer hits) to fit the limit; max_chars raises it.]"
            return text
    cut = text.rfind("\n", 0, limit)
    return (
        text[: cut if cut > 0 else limit]
        + "\n[Output cut; narrow down the pattern or the path, or raise max_chars.]"
    )
