"""Tests of the demo package."""

from pkg.core import clamp, words


def test_clamp_limits_the_value() -> None:
    assert clamp(5, 0, 3) == 3


def test_words_are_lower_case() -> None:
    assert words("A B") == ["a", "b"]
