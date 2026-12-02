"""Tests of the library."""

from mathlib import add, clamp


def test_add() -> None:
    """Add two numbers."""
    assert add(1, 2) == 3


def test_clamp() -> None:
    """Limit a number."""
    assert clamp(9, 0, 5) == 5
