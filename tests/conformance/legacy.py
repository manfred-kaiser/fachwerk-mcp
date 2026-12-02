# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The legacy scenario: a project that is not clean under the recommended chain, and a correct change.

For files spread over the project one clean function is added through the real toolbox. The gate must not refuse it because of what the file had before (the baseline), and the
report must not list those findings (it counts them). The result per file: whether the write went through, how many existing findings were counted, how many were listed, and
the time the gate took (the first change of a file also pays for the before state, which the cache then keeps).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fachwerk_mcp.code.toolbox.helpers import ToolError
from tests.conformance import differential

if TYPE_CHECKING:
    from pathlib import Path

HELPER = 'def conformance_helper_value() -> int:\n    """Return a number (added by the harness)."""\n    return 1\n'
COUNTED = re.compile(r"\((\d+) existing findings")
LISTED = re.compile(r"^- ", re.MULTILINE)


@dataclass
class LegacyResult:
    """What one correct change in a file of a legacy project did."""

    rel: str
    written: bool
    counted: int
    listed: int
    seconds: float
    reason: str = ""


def run(
    name: str, source: Path, profile: str, files: list[str], scratch: Path, python: str
) -> list[LegacyResult]:
    """Add a clean function to each file through the toolbox of a copy of the project and report."""
    work = differential.Run(
        name,
        source,
        scratch / f"{name}-{profile}-legacy",
        profile,
        python,
        scratch / f"{name}-{profile}-legacy-tmp",
    )
    results: list[LegacyResult] = []
    for rel in files:
        box, _seen = work.toolbox()
        started = time.monotonic()
        try:
            answer = box.add_code(rel, HELPER, "", "end")
            reason = ""
        except ToolError as error:
            answer, reason = "", str(error)[:300]
        written = "conformance_helper_value" in (work.work / rel).read_text(
            encoding="utf-8"
        )
        found = COUNTED.search(answer)
        counted = int(found.group(1)) if found else 0
        results.append(
            LegacyResult(
                rel,
                written,
                counted,
                len(LISTED.findall(answer)),
                time.monotonic() - started,
                reason,
            )
        )
        work.restore({rel})
    return results
