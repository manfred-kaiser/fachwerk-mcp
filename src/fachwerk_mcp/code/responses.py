# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The wording that the tools share when they refuse or offer a choice: the `Next:` line."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Sequence

#: the most targets one `Next:` line offers
MAX_CANDIDATES: Final = 5


def next_targets(targets: Sequence[str]) -> str:
    """Return the `Next:` line that offers targets to choose from, written the way they are passed (empty for none); only the first `MAX_CANDIDATES` are named."""
    if not targets:
        return ""
    shown = " | ".join(f'"{target}"' for target in targets[:MAX_CANDIDATES])
    more = (
        f" (+{len(targets) - MAX_CANDIDATES} more)"
        if len(targets) > MAX_CANDIDATES
        else ""
    )
    return f"Next: target={shown}{more}"
