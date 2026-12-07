# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""What a write would do, as text: the preview that a tool answers with `dry_run`, for one file and for several."""

from __future__ import annotations

import difflib
from typing import TYPE_CHECKING, Final

from fachwerk_mcp.code.replace import PREVIEW_MARK

if TYPE_CHECKING:
    from fachwerk_mcp.code.gate_verdict import Verdict

#: most lines of the diff that the preview of one file shows
PREVIEW_DIFF_LINES: Final = 60


def diff_text(rel: str, before: str, after: str) -> str:
    """Return the change of a file as a unified diff, cut after `PREVIEW_DIFF_LINES` lines."""
    diff = list(
        difflib.unified_diff(
            before.splitlines(),
            after.splitlines(),
            f"a/{rel}",
            f"b/{rel}",
            lineterm="",
            n=2,
        )
    )
    more = len(diff) - PREVIEW_DIFF_LINES
    shown = "\n".join(diff[:PREVIEW_DIFF_LINES])
    return shown + (f"\n[+{more} more lines]" if more > 0 else "")


def file_preview(rel: str, before: str, verdict: Verdict) -> str:
    """Return what a write of the checked text would do to one file: the report of the gate and the change as a diff."""
    after = verdict.text
    if after == before:
        return f"No change: {rel} is already like this."
    verb = "changed" if before else "created"
    return (
        f"{rel} would be {verb}.\n{verdict.report()}\n{diff_text(rel, before, after)}"
    )


def preview_answer(*parts: str) -> str:
    """Return the answer of a preview: its mark, then the parts."""
    return "\n".join([PREVIEW_MARK, *parts])
