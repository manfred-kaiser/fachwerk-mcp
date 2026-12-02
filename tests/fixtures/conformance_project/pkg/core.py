"""Plain functions: nothing here is meant to be tricky."""

from __future__ import annotations


def clamp(value: int, low: int, high: int) -> int:
    """Return `value` limited to the range from `low` to `high`."""
    return max(low, min(value, high))


def words(text: str) -> list[str]:
    """Return the words of a text, lower case."""
    return [word.lower() for word in text.split()]
