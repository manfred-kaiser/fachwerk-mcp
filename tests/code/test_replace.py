# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Search and replace across files: numbered hits, the preview as a diff and the choice of single hits."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.regex_edit import MAX_MATCHES
from fachwerk_mcp.code.replace import (
    PREVIEW_MARK,
    PREVIEW_WIDTH,
    ReplaceError,
    apply_hits,
    find_replace_hits,
    preview_hit,
    select_numbers,
)

if TYPE_CHECKING:
    from fachwerk_mcp.code.replace import Hit

ONE = '''"""One."""

OLD_NAME = 1


def read() -> int:
    """Read it."""
    return OLD_NAME + 1
'''

TWO = '''"""Two."""

from one import OLD_NAME


def twice() -> int:
    """Use it."""
    return OLD_NAME * 2
'''


def literal(text: str, pattern: str, replacement: str, first: int = 1) -> list[Hit]:
    return find_replace_hits(
        "a.py", text, pattern, replacement, regex=False, first_number=first
    )


def test_literal_hits_are_numbered_with_lines() -> None:
    hits = literal("x = 1\ny = x\n", "x", "z", first=5)
    assert [h.number for h in hits] == [5, 6]
    assert [h.line for h in hits] == [1, 2]
    assert apply_hits("x = 1\ny = x\n", hits) == "z = 1\ny = z\n"


def test_hits_carry_file_range_piece_and_lines() -> None:
    (hit,) = literal("a\nbc\nd", "bc", "XY")
    assert (hit.rel, hit.start, hit.end, hit.piece) == ("a.py", 2, 4, "XY")
    assert (hit.line, hit.end_line) == (2, 2)
    (span,) = literal("a\nb\nc\n", "b\nc", "z")
    assert (span.line, span.end_line) == (2, 3)


def test_literal_hits_do_not_overlap() -> None:
    hits = literal("aaaa", "aa", "b")
    assert [(h.start, h.end) for h in hits] == [(0, 2), (2, 4)]
    assert apply_hits("aaaa", hits) == "bb"


def test_the_literal_pattern_is_exact_text_not_a_pattern() -> None:
    hits = literal("a.c abc a.c", "a.c", "X")
    assert apply_hits("a.c abc a.c", hits) == "X abc X"
    assert literal("nothing here", "zzz", "y") == []


def test_regex_hits_expand_back_references() -> None:
    text = "return (OLD_NAME) + 1\n"
    hits = find_replace_hits(
        "a.py",
        text,
        r"return \((\w+)\) \+ (\d)",
        r"return \2 + \1",
        regex=True,
        first_number=1,
    )
    assert apply_hits(text, hits) == "return 1 + OLD_NAME\n"


def test_unicode_text_is_matched_by_character() -> None:
    text = "größe = 1\nprint(größe)\n"
    hits = literal(text, "größe", "umfang")
    assert [h.line for h in hits] == [1, 2]
    assert apply_hits(text, hits) == "umfang = 1\nprint(umfang)\n"


@pytest.mark.parametrize(
    ("pattern", "regex", "message"),
    [
        ("", False, "The search pattern is empty. Nothing was written."),
        ("x*", True, "also matches an empty place (in a.py). Nothing was written."),
        ("(", True, ""),
    ],
)
def test_bad_patterns_are_refused(pattern: str, *, regex: bool, message: str) -> None:
    with pytest.raises(ReplaceError) as caught:
        find_replace_hits("a.py", "x", pattern, "y", regex=regex, first_number=1)
    assert message in str(caught.value)
    assert not any(ord(c) > 127 for c in str(caught.value))


def test_too_many_matches_in_one_file_are_refused() -> None:
    with pytest.raises(ReplaceError, match="Nothing was written"):
        find_replace_hits(
            "big.py",
            "x" * (MAX_MATCHES + 1),
            "x",
            "y",
            regex=True,
            first_number=1,
        )


def test_choices() -> None:
    assert select_numbers("1,3-5", 6) == {1, 3, 4, 5}
    assert select_numbers("", 3) == {1, 2, 3}
    assert select_numbers("  ", 3) == {1, 2, 3}
    assert select_numbers("1 2,,4", 4) == {1, 2, 4}
    assert select_numbers("2-2", 3) == {2}


@pytest.mark.parametrize("bad", ["0", "x", "2-9", "3-1", "1-", "-2"])
def test_wrong_choices_are_errors(bad: str) -> None:
    with pytest.raises(ReplaceError, match="Nothing was written"):
        select_numbers(bad, 4)


def test_the_two_kinds_of_wrong_choice_say_different_things() -> None:
    with pytest.raises(ReplaceError, match="must consist of numbers"):
        select_numbers("x", 4)
    with pytest.raises(ReplaceError, match="there are 1 to 4"):
        select_numbers("9", 4)


def test_apply_hits_changes_only_the_chosen_hits_in_any_order() -> None:
    text = ONE + TWO
    hits = literal(text, "OLD_NAME", "NEW_NAME")
    assert len(hits) == 4
    chosen = [hits[3], hits[1]]  # unsorted on purpose
    result = apply_hits(text, chosen)
    assert result.count("NEW_NAME") == 2
    assert result.count("OLD_NAME") == 2
    assert apply_hits(text, []) == text


def test_the_preview_shows_numbers_places_and_both_versions_of_the_line() -> None:
    hit, *_rest = literal(ONE, "OLD_NAME", "NEW_NAME", first=7)
    assert preview_hit(ONE, hit) == [
        "[7] a.py:3",
        "- OLD_NAME = 1",
        "+ NEW_NAME = 1",
    ]


def test_the_preview_of_a_multi_line_hit_shows_all_lines() -> None:
    text = "a = 1\nb = (\n    2\n)\nc = 3\n"
    (hit,) = literal(text, "(\n    2\n)", "[2]")
    rows = preview_hit(text, hit)
    assert rows[0] == "[1] a.py:2"
    assert rows[1:4] == ["- b = (", "-     2", "- )"]
    assert rows[4:] == ["+ b = [2]"]


def test_a_long_line_is_shortened_in_the_preview() -> None:
    text = "x" * 300 + " TARGET\n"
    (hit,) = literal(text, "TARGET", "T")
    rows = preview_hit(text, hit)
    assert all(len(row) <= PREVIEW_WIDTH + 2 for row in rows[1:])
    assert rows[1].endswith("…")


def test_the_preview_mark_is_english() -> None:
    assert PREVIEW_MARK == "Preview, nothing was written"
