"""Handlers of the service."""

from util.text import shout


def greet(name: str) -> str:
    """Return a loud greeting."""
    return shout(f"hello {name}")
