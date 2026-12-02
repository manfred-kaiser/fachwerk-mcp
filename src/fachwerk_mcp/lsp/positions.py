# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Positions in text: lines and columns of the public data (1-based, counted in characters) and what the server counts (0-based, in the encoding it negotiated).

A language server counts columns in UTF-16 code units, UTF-8 bytes or UTF-32 code points, whichever was agreed in `initialize`. Everything that leaves this
package counts in Python characters (code points), so that `line[column - 1]` is the character. A line with non-ASCII text needs the conversion; an ASCII
line never does.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from fachwerk_mcp.lsp.models import Position, Range

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fachwerk_mcp.lsp.models import TextEdit

UTF8 = "utf-8"
UTF16 = "utf-16"
UTF32 = "utf-32"
#: the encodings the client offers in `initialize`, best first
OFFERED_ENCODINGS = (UTF8, UTF16)
DEFAULT_ENCODING = UTF16
LINE_BREAK = re.compile(r"\r\n|\n|\r")
#: BMP limit: characters above it are two UTF-16 code units
BMP_MAX = 0xFFFF
#: a name longer than this is pointed at in its middle (a position on the name itself, not on its first character)
MIN_CENTRE = 3


class PositionCodec:
    """Converts a column between characters and the unit of the negotiated encoding."""

    def __init__(self, encoding: str = DEFAULT_ENCODING) -> None:
        """Take the encoding the server chose; an unknown name means the default of the protocol (UTF-16)."""
        self.encoding = (
            encoding if encoding in (UTF8, UTF16, UTF32) else DEFAULT_ENCODING
        )

    def width(self, char: str) -> int:
        """Return how many units one character takes in this encoding."""
        code = ord(char)
        if self.encoding == UTF8:
            return len(char.encode("utf-8"))
        if self.encoding == UTF16:
            return 2 if code > BMP_MAX else 1
        return 1

    def to_server(self, line: str, column: int) -> int:
        """Return the unit offset of a 0-based character column in a line (a column behind the line end counts the line, then one unit per missing character)."""
        if line.isascii():
            return column
        head = line[:column]
        return sum(self.width(c) for c in head) + max(0, column - len(line))

    def from_server(self, line: str, units: int) -> int:
        """Return the 0-based character column of a unit offset in a line (an offset inside a character points at that character, one behind the end at the end)."""
        if line.isascii():
            return units
        used = 0
        for index, char in enumerate(line):
            width = self.width(char)
            if used + width > units:
                return index
            used += width
        return len(line) + max(0, units - used)


def split_lines(text: str) -> list[str]:
    r"""Split a text at the line breaks the protocol knows (`\\n`, `\\r\\n`, `\\r`); a text always has at least one (maybe empty) line."""
    return LINE_BREAK.split(text)


def locate(text: str, line: int, symbol: str, name: str = "") -> Position:
    """Return the position of `symbol` on a line (lines from 1): a name, not a column, is what a caller knows.

    A name longer than three characters is pointed at in its middle. `ValueError` says what is wrong (line out of range, name not on the line) in words that
    help the caller to correct the call; `name` is the file name for the message.
    """
    rows = split_lines(text)
    where = f" of {name}" if name else ""
    if not 1 <= line <= len(rows):
        msg = f"There is no line {line}{where} (the file has {len(rows)} lines)."
        raise ValueError(msg)
    column = rows[line - 1].find(symbol) if symbol else 0
    if column < 0:
        near = [str(i + 1) for i, row in enumerate(rows) if symbol in row][:4]
        hint = (
            f"It is on line {', '.join(near)}."
            if near
            else "It does not occur in this file."
        )
        msg = f"`{symbol}` is not on line {line}{where}: {rows[line - 1].strip()[:100]}. {hint}"
        raise ValueError(msg)
    centre = len(symbol) // 2 if len(symbol) > MIN_CENTRE else 0
    return Position(line, column + centre + 1)


def line_starts(text: str) -> list[int]:
    """Return the character offset at which each line of the text starts."""
    starts = [0]
    starts.extend(match.end() for match in LINE_BREAK.finditer(text))
    return starts


def _offset(text: str, starts: Sequence[int], position: Position) -> int:
    """Return the character offset of a position, clamped into the text (a column behind the end of a line is the end of the line)."""
    index = position.line - 1
    if index >= len(starts):
        return len(text)
    if index < 0:
        return 0
    start = starts[index]
    end = starts[index + 1] if index + 1 < len(starts) else len(text)
    while end > start and text[end - 1] in "\r\n":
        end -= 1
    return min(start + max(position.column - 1, 0), end)


def apply_edits(text: str, edits: Sequence[TextEdit]) -> str:
    """Apply text edits (positions in characters, 1-based) to a text; the edits refer to the original text, so they are applied from the end."""
    starts = line_starts(text)
    spans = sorted(
        (
            (
                _offset(text, starts, e.range.start),
                _offset(text, starts, e.range.end),
                e.new_text,
            )
            for e in edits
        ),
        key=lambda item: (item[0], item[1]),
        reverse=True,
    )
    result = text
    for start, end, new_text in spans:
        result = result[:start] + new_text + result[end:]
    return result


def whole_range(text: str) -> Range:
    """Return the range of a whole text."""
    rows = split_lines(text)
    return Range(Position(1, 1), Position(len(rows), len(rows[-1]) + 1))
