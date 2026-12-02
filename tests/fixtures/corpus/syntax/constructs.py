"""Constructs of the Python syntax for the tests of the code tools (one of each, small and neutral)."""

from __future__ import annotations

import functools
import typing
from typing import TYPE_CHECKING, overload

if TYPE_CHECKING:
    from collections.abc import Callable

    ConfigMap = dict[str, str]

MODULE_LIMIT = 10
ANNOTATED_LIMIT: int = 20
FIRST, SECOND = 1, 2
LONG_TEXT = (
    "first part of a text that is written over several lines "
    "second part of the text that goes on "
    "third part"
)
type Pair = tuple[int, int]
type Box[T] = list[T]


def decorated_once(function: Callable[..., int]) -> Callable[..., int]:
    """Return the function unchanged."""
    return function


def with_arguments(label: str) -> Callable[..., Callable[..., int]]:
    """Return a decorator that keeps the signature."""

    def wrap(function: Callable[..., int]) -> Callable[..., int]:
        @functools.wraps(function)
        def inner(*args: int, **kwargs: int) -> int:
            return function(*args, **kwargs)

        return inner

    return wrap


@decorated_once
@with_arguments("x")
def double(value: int) -> int:
    """Return twice the value."""
    return value * 2


async def fetch(url: str) -> str:
    """Return the url (stand-in for an async call)."""
    result = await echo(url)
    return result


async def echo(text: str) -> str:
    """Return the text."""
    return text


def outer(base: int) -> Callable[[int], int]:
    """Return a function that adds `base`."""

    def inner(value: int) -> int:
        return base + value

    return inner


class Settings:
    """Holds the settings."""

    limit = 5
    name: str = "default"
    flags: typing.ClassVar[int] = 3

    def __init__(self) -> None:
        """Start with a secret."""
        self._secret = 1

    @property
    def secret(self) -> int:
        """Return the secret."""
        return self._secret

    @secret.setter
    def secret(self, value: int) -> None:
        self._secret = value

    @staticmethod
    def make() -> Settings:
        """Return new settings."""
        return Settings()

    @classmethod
    def named(cls, name: str) -> Settings:
        """Return settings with a name."""
        item = cls()
        item.name = name
        return item

    class Meta:
        """Options of the settings."""

        ordering = ("name",)


@overload
def convert(value: int) -> str: ...
@overload
def convert(value: str) -> int: ...
def convert(value: int | str) -> int | str:
    """Convert between int and str."""
    if isinstance(value, int):
        return str(value)
    return int(value)


if MODULE_LIMIT > 5:

    def limited() -> str:
        """Return a word for big limits."""
        return "big"

else:

    def limited() -> str:
        """Return a word for small limits."""
        return "small"


def classify(value: object) -> str:
    """Name the shape of a value."""
    match value:
        case int():
            return "int"
        case [first, *rest]:
            return f"list {first} {len(rest)}"
        case {"key": key}:
            return str(key)
        case _:
            return "other"


SQUARE = lambda value: value * value  # noqa: E731


def walrus(items: list[int]) -> int:
    """Return the count when there are more than two items."""
    if (count := len(items)) > 2:
        return count
    return 0


def formatted(name: str, width: int = 8) -> str:
    """Return a formatted text."""
    return f"{name:>{width}} {name!r} {{literal}}"
