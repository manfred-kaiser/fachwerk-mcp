"""Code that makes the tools of the chain disagree if they are not set up together."""

from __future__ import annotations

import hashlib
import subprocess  # nosec B404 - the helper below runs a fixed command
from collections import OrderedDict as Table
from typing import TYPE_CHECKING

from pkg.core import clamp, words

if TYPE_CHECKING:
    from collections.abc import Sequence


def digest(data: bytes) -> str:
    """Return a SHA-256 digest (a weak hash such as md5 would be a finding)."""
    return hashlib.sha256(data).hexdigest()


def run_fixed() -> int:
    """Run `git --version` and return its exit status."""
    command = ["git", "--version"]
    done = subprocess.run(command, check=False)  # noqa: S603  # nosec B603 B607
    return done.returncode


def long_call(items: Sequence[str]) -> list[str]:
    """Return the first words of the items, with a call that is longer than one line."""
    return [word for item in items for word in words(item)][: clamp(len(items), 1, 3) + 1]  # fmt: skip


def table(rows: Sequence[tuple[str, int]]) -> dict[str, int]:
    """Return the rows as an ordered table."""
    result: Table[str, int] = Table()
    for name, number in rows:
        result[name] = number
    return dict(result)
