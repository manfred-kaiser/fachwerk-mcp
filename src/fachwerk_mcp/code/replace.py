# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Search and replace across files (for the tool `replace_in_files`): numbered hits, a preview like a diff, and the choice of single hits.

The searching is pure (texts in, hits out); the tool `replace_in_files` reads the files, runs every changed file through the write gate and writes all or nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

from fachwerk_mcp.code.regex_edit import (
    MAX_MATCHES,
    RegexError,
    compile_pattern,
    expand_all,
)

#: most hits of one call (more means the pattern is too broad)
MAX_HITS = 2000
#: the start of the answer of a preview (nothing was written, and that is no failure)
PREVIEW_MARK = "Preview, nothing was written"
#: most hits the preview shows
PREVIEW_HITS = 40
#: longest line the preview shows
PREVIEW_WIDTH = 120


class ReplaceError(Exception):
    """A call that cannot be carried out; the message is meant for the model."""


@dataclass(frozen=True)
class Hit:
    """One place a pattern was found: its number in the whole result, the file, the text range and the replacement."""

    number: int
    rel: str
    start: int
    end: int
    piece: str
    line: int
    end_line: int


def find_replace_hits(
    rel: str,
    text: str,
    pattern: str,
    replacement: str,
    *,
    regex: bool,
    first_number: int,
) -> list[Hit]:
    """Return the hits of `pattern` in `text`, numbered from `first_number` (literal: exact text; regex: with back references in `replacement`)."""
    spans: list[tuple[int, int]] = []
    pieces: list[str] = []
    if regex:
        try:
            found = list(compile_pattern(pattern).finditer(text))
            if any(item.start() == item.end() for item in found):
                msg = f"The pattern also matches an empty place (in {rel}). Nothing was written. Change the pattern so that it matches at least one character."
                raise ReplaceError(msg)
            if len(found) > MAX_MATCHES:
                msg = f"The pattern matches {len(found)} times in {rel} (at most {MAX_MATCHES} per file). Nothing was written. Make the pattern more precise."
                raise ReplaceError(msg)
            pieces = expand_all(found, replacement) if found else []
        except RegexError as error:
            raise ReplaceError(str(error)) from None
        spans = [(item.start(), item.end()) for item in found]
    elif pattern:
        at = text.find(pattern)
        while at >= 0:
            spans.append((at, at + len(pattern)))
            at = text.find(pattern, at + len(pattern))
        pieces = [replacement] * len(spans)
    else:
        msg = "The search pattern is empty. Nothing was written. Give a pattern."
        raise ReplaceError(msg)
    return [
        Hit(
            first_number + index,
            rel,
            start,
            end,
            piece,
            text.count("\n", 0, start) + 1,
            text.count("\n", 0, end) + 1,
        )
        for index, ((start, end), piece) in enumerate(zip(spans, pieces, strict=True))
    ]


def select_numbers(spec: str, total: int) -> set[int]:
    """Return the hit numbers of a choice like `1,3-5`; an empty choice means every hit."""
    if not spec.strip():
        return set(range(1, total + 1))
    chosen: set[int] = set()
    for part in spec.replace(" ", ",").split(","):
        if not part:
            continue
        low, dash, high = part.partition("-")
        try:
            first = int(low)
            last = int(high) if dash else first
        except ValueError:
            msg = f'hits must consist of numbers like "1,3-5", not "{part}". Nothing was written.'
            raise ReplaceError(msg) from None
        if first < 1 or last < first or last > total:
            msg = f"Hit {part} does not exist (there are 1 to {total}). Nothing was written. Choose numbers from the preview (dry_run=true)."
            raise ReplaceError(msg)
        chosen.update(range(first, last + 1))
    return chosen


def apply_hits(text: str, hits: list[Hit]) -> str:
    """Return `text` with the given hits (of this one file) replaced."""
    out: list[str] = []
    last = 0
    for hit in sorted(hits, key=lambda h: h.start):
        out.append(text[last : hit.start])
        out.append(hit.piece)
        last = hit.end
    out.append(text[last:])
    return "".join(out)


def _shorten(line: str) -> str:
    """Return a line shortened for the preview."""
    return line if len(line) <= PREVIEW_WIDTH else line[: PREVIEW_WIDTH - 1] + "…"


def preview_hit(text: str, hit: Hit) -> list[str]:
    """Return the diff lines of one hit: its number and place, the whole lines before (`-`) and after (`+`)."""
    line_start = text.rfind("\n", 0, hit.start) + 1
    line_end = text.find("\n", hit.end)
    line_end = len(text) if line_end < 0 else line_end
    before = text[line_start:line_end].split("\n")
    after = (text[line_start : hit.start] + hit.piece + text[hit.end : line_end]).split(
        "\n"
    )
    rows = [f"[{hit.number}] {hit.rel}:{hit.line}"]
    rows.extend(f"- {_shorten(row)}" for row in before)
    rows.extend(f"+ {_shorten(row)}" for row in after)
    return rows
