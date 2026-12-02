"""The functions of the library."""


def add(left: int, right: int) -> int:
    """Return the sum."""
    return left + right


def clamp(value: int, low: int, high: int) -> int:
    """Return the value limited to the range."""
    return max(low, min(value, high))
