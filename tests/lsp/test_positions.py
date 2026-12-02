# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Columns in characters and in the units of the negotiated encoding; text edits; the position of a name."""

from __future__ import annotations

import pytest

from fachwerk_mcp.lsp.models import Position, Range, TextEdit
from fachwerk_mcp.lsp.positions import (
    PositionCodec,
    apply_edits,
    locate,
    split_lines,
    whole_range,
)

LINE = 'äb = "é€😀"; value = 1'
VALUE = LINE.index("value")


def test_ascii_lines_are_never_converted() -> None:
    for encoding in ("utf-8", "utf-16", "utf-32"):
        codec = PositionCodec(encoding)
        assert codec.to_server("abc = 1", 4) == 4
        assert codec.from_server("abc = 1", 4) == 4


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-32"])
def test_a_column_after_non_ascii_text_is_converted_both_ways(encoding: str) -> None:
    # ä and é take 2 bytes, € 3, 😀 4 bytes and 2 UTF-16 units
    assert VALUE == 12
    codec = PositionCodec(encoding)
    got = codec.to_server(LINE, VALUE)
    expected = {"utf-8": len(LINE[:VALUE].encode("utf-8")), "utf-16": 13, "utf-32": 12}[
        encoding
    ]
    assert got == expected
    assert codec.from_server(LINE, got) == VALUE


def test_the_default_is_utf16_and_an_unknown_name_means_the_default() -> None:
    assert PositionCodec().encoding == "utf-16"
    assert PositionCodec("latin-1").encoding == "utf-16"
    assert PositionCodec("utf-8").encoding == "utf-8"


def test_a_unit_inside_a_character_points_at_that_character() -> None:
    codec = PositionCodec("utf-8")
    assert codec.from_server("é1", 1) == 0
    assert codec.from_server("é1", 2) == 1
    assert PositionCodec("utf-16").from_server("😀x", 1) == 0


def test_a_column_behind_the_end_of_the_line_is_kept_in_distance() -> None:
    assert PositionCodec("utf-8").to_server("é", 3) == 4


def test_lines_are_split_at_the_breaks_of_the_protocol() -> None:
    assert split_lines("a\nb\r\nc\rd") == ["a", "b", "c", "d"]
    assert split_lines("") == [""]


def test_locate_points_into_the_middle_of_a_long_name() -> None:
    text = "x = 1\nresult = compute(1)\n"
    assert locate(text, 2, "compute") == Position(2, 10 + 3)
    assert locate(text, 1, "x") == Position(1, 1)


def test_locate_says_what_is_wrong() -> None:
    text = "a = 1\nb = compute(2)\n"
    with pytest.raises(ValueError, match="no line 9"):
        locate(text, 9, "a", "m.py")
    with pytest.raises(ValueError, match="on line 2"):
        locate(text, 1, "compute")
    with pytest.raises(ValueError, match="does not occur"):
        locate(text, 1, "zzz")


def edit(start: tuple[int, int], end: tuple[int, int], text: str) -> TextEdit:
    return TextEdit(Range(Position(*start), Position(*end)), text)


def test_edits_refer_to_the_original_text_and_are_applied_from_the_end() -> None:
    text = "one two\nthree\n"
    result = apply_edits(
        text,
        [
            edit((1, 1), (1, 4), "1"),
            edit((2, 1), (2, 6), "3"),
            edit((1, 5), (1, 8), "2"),
        ],
    )
    assert result == "1 2\n3\n"


def test_edits_past_the_end_are_clamped_and_a_whole_file_edit_works() -> None:
    text = "a\nb\n"
    assert apply_edits(text, [edit((1, 1), (9, 1), "")]) == ""
    assert apply_edits(text, [edit((1, 99), (1, 99), "!")]) == "a!\nb\n"
    assert apply_edits("x\r\ny\r\n", [edit((2, 1), (2, 2), "Y")]) == "x\r\nY\r\n"


def test_the_range_of_a_whole_text() -> None:
    assert whole_range("ab\ncde") == Range(Position(1, 1), Position(2, 4))
