# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The grammar of a target (`code/selector.py`): what a text says, before the project decides what it names."""

from __future__ import annotations

import pytest

from fachwerk_mcp.code import selector
from fachwerk_mcp.code.selector import Selector, SelectorError, parse


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("", selector.EMPTY),
        ("   ", selector.EMPTY),
        (".", selector.BARE),
        ("pkg/models.py", selector.BARE),
        ("pkg/", selector.BARE),
        ("Article", selector.BARE),
        ("Article.headline", selector.BARE),
        ("Article/headline", selector.BARE),
        ("headline#2", selector.BARE),
        ("pkg/models.py:Article.headline", selector.SYMBOL),
        ("pkg/models.py:Article.headline#2", selector.SYMBOL),
        ("pkg/models.py:25", selector.LINES),
        ("pkg/models.py:10-40", selector.LINES),
        ("pkg/models.py:10-", selector.LINES),
        ("pkg/models.py:-40", selector.LINES),
        ("pkg:requests.api", selector.PACKAGE),
        ("pkg:requests.api:Session.get", selector.PACKAGE),
        ("./a:b.py", selector.PATH),
    ],
)
def test_a_text_is_read_as_what_it_says(text: str, kind: str) -> None:
    assert parse(text).kind == kind


def test_a_bare_word_stays_bare_because_the_project_decides() -> None:
    assert parse("models") == Selector(selector.BARE, "models")


def test_surrounding_blanks_do_not_count() -> None:
    assert parse("  pkg/models.py:Article  ") == parse("pkg/models.py:Article")


def test_a_symbol_behind_a_path_has_its_name_path_and_ordinal() -> None:
    found = parse("pkg/models.py:Article.headline#2")
    assert found.path == "pkg/models.py"
    assert found.parts == ("Article", "headline")
    assert found.ordinal == 2
    assert found.symbol == "Article.headline#2"


@pytest.mark.parametrize(
    ("text", "ordinal"),
    [("a.py:value", 0), ("a.py:value#1", 1), ("a.py:value#3", 3), ("a.py:value[0]", 1)],
)
def test_the_ordinal_counts_from_one_and_a_bracket_from_zero(
    text: str, ordinal: int
) -> None:
    assert parse(text).ordinal == ordinal


def test_the_slash_between_class_and_method_is_read_as_a_dot() -> None:
    assert parse("pkg/models.py:Article/headline").parts == ("Article", "headline")


@pytest.mark.parametrize(
    ("text", "first", "last"),
    [
        ("a.py:25", 25, 25),
        ("a.py:10-40", 10, 40),
        ("a.py:10-", 10, 0),
        ("a.py:-40", 0, 40),
    ],
)
def test_a_span_of_lines_has_its_ends_and_zero_for_an_open_one(
    text: str, first: int, last: int
) -> None:
    found = parse(text)
    assert (found.path, found.first, found.last) == ("a.py", first, last)


def test_a_library_has_its_module_and_may_name_a_symbol() -> None:
    plain = parse("pkg:requests.api")
    assert (plain.module, plain.parts) == ("requests.api", ())
    named = parse("pkg:requests.api:Session.get#2")
    assert (named.module, named.parts, named.ordinal) == (
        "requests.api",
        ("Session", "get"),
        2,
    )


def test_lib_is_a_folder_name_and_not_a_prefix() -> None:
    """`lib/` is a common folder: `lib:foo` reads as the file or folder `lib` and a symbol, never as a library."""
    found = parse("lib:foo")
    assert found.kind == selector.SYMBOL
    assert found.path == "lib"


def test_a_leading_dot_slash_keeps_the_colon_in_the_name() -> None:
    found = parse("./a:b.py")
    assert found.kind == selector.PATH
    assert found.path == "a:b.py"


@pytest.mark.parametrize(
    "text",
    ["pkg/models.py:", ":Article", "pkg:", "pkg:1bad", "pkg:requests.api:", "a.py:#2"],
)
def test_a_text_that_is_no_target_is_refused_and_says_what_a_target_is(
    text: str,
) -> None:
    with pytest.raises(SelectorError) as caught:
        parse(text)
    assert selector.TARGET_HELP in str(caught.value)
