# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Replacement by a regular expression: matching rules, messages, back references."""

from __future__ import annotations

import pytest

from fachwerk_mcp.code.regex_edit import (
    MAX_MATCHES,
    MAX_PATTERN,
    RegexError,
    check_mode,
    compile_pattern,
    expand_all,
    match_lines,
    regex_matches,
    regex_replace,
    wants_multiple,
)

SAMPLE = '''"""Sample."""

LEVEL = 1


def first() -> int:
    """One."""
    return compute(1, 2)


def second() -> int:
    """Two."""
    return compute(3, 4)
'''

NOTES = "# Notes\n\nversion: 1.2.3\nversion: 4.5.6\n"


def apply(text: str, pattern: str, replacement: str, *, many: bool = False) -> str:
    found = regex_matches(text, pattern, "the file", allow_multiple=many)
    return regex_replace(text, found, expand_all(found, replacement))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, True),
        ("true", True),
        (" TRUE ", True),
        ("1", True),
        ("yes", True),
        (False, False),
        ("false", False),
        ("", False),
        (None, False),
        (1, False),
    ],
)
def test_wants_multiple(value: object, *, expected: bool) -> None:
    assert wants_multiple(value) is expected


def test_mode_is_normalized_and_defaults_to_literal() -> None:
    assert check_mode("Regex") == "regex"
    assert check_mode(" literal ") == "literal"
    assert check_mode("") == "literal"


def test_a_wrong_mode_is_refused() -> None:
    with pytest.raises(RegexError, match='mode must be "literal" or "regex"'):
        check_mode("fuzzy")


def test_one_match_with_back_references() -> None:
    result = apply(SAMPLE, r"compute\((1), (2)\)", r"compute(\2, \1)")
    assert "compute(2, 1)" in result
    assert "compute(3, 4)" in result


def test_named_groups() -> None:
    assert apply("a=1", r"(?P<k>\w)=(?P<v>\d)", r"\g<v>=\g<k>") == "1=a"


def test_several_matches_are_refused_with_a_list() -> None:
    with pytest.raises(RegexError) as caught:
        apply(SAMPLE, r"compute\((\d), (\d)\)", r"x")
    message = str(caught.value)
    assert "matches 2 times" in message
    assert "allow_multiple=true" in message
    assert "Line 8:" in message
    assert "Line 13:" in message


def test_the_list_of_matches_is_cut_after_five() -> None:
    text = "".join(f"item{n}\n" for n in range(8))
    with pytest.raises(RegexError, match=r"\(and 3 more\)"):
        apply(text, r"item\d", "x")


def test_allow_multiple_replaces_every_match() -> None:
    result = apply(SAMPLE, r"compute\((\d), (\d)\)", r"compute(\2, \1)", many=True)
    assert "compute(2, 1)" in result
    assert "compute(4, 3)" in result


def test_lines_anchor_with_multiline() -> None:
    result = apply(
        NOTES, r"^version: (\d+)\.(\d+)\.(\d+)$", r"version: \1.\2", many=True
    )
    assert result == "# Notes\n\nversion: 1.2\nversion: 4.5\n"


def test_dot_star_question_spans_lines() -> None:
    result = apply(NOTES, r"# Notes.*?version: 1", "# Changed\n\nversion: 1")
    assert result.startswith("# Changed\n\nversion: 1.2.3")


def test_no_match_is_refused_and_names_the_label() -> None:
    with pytest.raises(RegexError, match="matches nowhere in the file"):
        apply(SAMPLE, r"nothing_here_\d", "x")


def test_an_empty_match_is_refused() -> None:
    with pytest.raises(RegexError, match="empty place"):
        apply(SAMPLE, r"x*", "y")


def test_an_empty_group_is_refused_because_it_is_the_parentheses_of_a_call() -> None:
    with pytest.raises(RegexError, match=r"empty group `\(\)`.*Write literal"):
        compile_pattern("detect_deployment()")
    with pytest.raises(RegexError, match="empty group"):
        compile_pattern(r"a\\()")  # an escaped backslash and then a group


def test_escaped_parentheses_and_groups_with_content_are_fine() -> None:
    assert compile_pattern(r"detect_deployment\(\)")
    assert compile_pattern(r"detect_(\w+)\(\)")
    assert compile_pattern(r"\\\(\)")  # backslash, then an escaped opening parenthesis


def test_a_broken_pattern_is_refused() -> None:
    with pytest.raises(RegexError, match="Invalid regular expression"):
        compile_pattern("compute(")


def test_an_empty_pattern_is_refused() -> None:
    with pytest.raises(RegexError, match="empty"):
        compile_pattern("")


def test_a_too_long_pattern_is_refused() -> None:
    with pytest.raises(RegexError, match="too long"):
        compile_pattern("a" * (MAX_PATTERN + 1))
    assert compile_pattern("a" * MAX_PATTERN).pattern == "a" * MAX_PATTERN


def test_too_many_matches_are_refused_even_with_allow_multiple() -> None:
    text = "x\n" * (MAX_MATCHES + 1)
    with pytest.raises(RegexError, match="at most"):
        apply(text, "x", "y", many=True)
    assert apply("x\n" * MAX_MATCHES, "x", "y", many=True) == "y\n" * MAX_MATCHES


def test_a_bad_group_in_the_replacement_is_refused() -> None:
    with pytest.raises(RegexError, match="replacement does not fit"):
        apply(SAMPLE, r"LEVEL = (\d)", r"\5")


def test_a_backslash_in_the_replacement_is_written_double() -> None:
    assert apply("a", "a", r"\\") == "\\"
    with pytest.raises(RegexError):
        apply("a", "a", "\\")


def test_match_lines_are_one_based() -> None:
    found = regex_matches(NOTES, r"version: \d", "n", allow_multiple=True)
    assert match_lines(NOTES, found) == [3, 4]


def test_crlf_text_matches_with_the_line_end_in_the_pattern() -> None:
    text = "a = 1\r\nb = 2\r\n"
    assert apply(text, r"a = 1\r\n", "a = 3\r\n") == "a = 3\r\nb = 2\r\n"


def test_unicode_text_and_pattern() -> None:
    assert apply("Grüße ☃ und ☃", r"Grüße (☃)", r"Hallo \1") == "Hallo ☃ und ☃"


def test_an_empty_text_has_no_match() -> None:
    with pytest.raises(RegexError, match="matches nowhere"):
        apply("", "a", "b")


def test_an_empty_replacement_deletes_the_match() -> None:
    assert apply("abc", "b", "") == "ac"


def test_regex_replace_keeps_the_text_around_the_matches() -> None:
    found = regex_matches("a1b2c", r"\d", "t", allow_multiple=True)
    assert regex_replace("a1b2c", found, ["X", "YY"]) == "aXbYYc"
    with pytest.raises(ValueError, match="shorter"):
        regex_replace("a1b2c", found, ["X"])
