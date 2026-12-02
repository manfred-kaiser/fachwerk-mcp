# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What a project already has under the chain of the gate: the magnitude (estimated from a sample of files) and the serious findings (named once, never blocking).

`profile_summary` and `server_info` show it, so that the first write in a project that is not clean does not come as a surprise: the findings that exist do not block
(`fachwerk_mcp.code.baseline`), they are only counted. The tools run on files as they are on disk (the results go to the cache of the baseline, so a later write finds the before
state of these files ready).
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fachwerk_mcp.code.abort import checkpoint

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from fachwerk_mcp.code.gate import CodeGate

#: the rules of bandit that name a serious weakness: a shell command (B602, B604, B605), weak hashes and ciphers (B303, B324, B304), an unsafe load (pickle B301/B302,
#: yaml B506, marshal B302), eval and exec (B307, B102), a disabled certificate check (B501), a hard-coded bind to all interfaces is not in the list (it is a design question)
HIGH_RULES = frozenset(
    {
        "B102",
        "B301",
        "B302",
        "B303",
        "B304",
        "B307",
        "B324",
        "B501",
        "B506",
        "B602",
        "B604",
        "B605",
    }
)
SKIPPED_FOLDERS = frozenset(
    {"node_modules", "__pycache__", "venv", "build", "dist", "site-packages"}
)
#: files in the sample (spread evenly over the sorted list of files)
SAMPLE_FILES = 8
#: the most files looked at for serious findings, and the seconds that may take
HIGH_SCAN_FILES = 400
HIGH_SCAN_SECONDS = 60.0
SHOWN_HIGH = 10


@dataclass
class Magnitude:
    """The existing findings of a project: counted on a sample, serious ones named."""

    files: int = 0
    sampled: int = 0
    by_tool: Counter[str] = field(default_factory=Counter)
    #: serious findings: (file, line, rule, text)
    high: list[tuple[str, int, str, str]] = field(default_factory=list)
    scanned: int = 0

    @property
    def estimate(self) -> int:
        """Return the number of findings estimated for the whole project (the sample scaled by the files)."""
        return (
            round(sum(self.by_tool.values()) * self.files / self.sampled)
            if self.sampled
            else 0
        )

    def lines(self) -> list[str]:
        """Return the summary as lines: the estimate with its basis, and the serious findings (the first ten and a count)."""
        out: list[str] = []
        if self.sampled:
            tools = ", ".join(
                f"{tool} {count}" for tool, count in sorted(self.by_tool.items())
            )
            out.append(
                f"Existing findings under the chain: about {self.estimate} (estimate from {self.sampled} of {self.files} files: {tools or 'none'}). "
                "They do not block a write; only what a change adds does."
            )
        if self.high:
            out.append(
                f"Serious existing findings ({len(self.high)}"
                + (
                    f", looked at {self.scanned} of {self.files} files"
                    if self.scanned < self.files
                    else ""
                )
                + "), named once here, they never block and are not repeated in write reports:"
            )
            out.extend(
                f"- {path}:{line} {code} {text}"
                for path, line, code, text in self.high[:SHOWN_HIGH]
            )
            if len(self.high) > SHOWN_HIGH:
                out.append(f"- and {len(self.high) - SHOWN_HIGH} more")
        return out


def python_files(root: Path) -> list[str]:
    """Return the Python files of a project (relative, sorted; hidden folders, virtual environments and build folders left out)."""
    found = []
    for path in root.rglob("*.py"):
        parts = path.relative_to(root).parts
        if any(
            p.startswith(".") or p in SKIPPED_FOLDERS or p.endswith(".egg-info")
            for p in parts[:-1]
        ):
            continue
        found.append("/".join(parts))
    return sorted(found)


def sample_files(files: Sequence[str], count: int) -> list[str]:
    """Return `count` files spread evenly over the list (the same files every time)."""
    if len(files) <= count:
        return list(files)
    step = len(files) / count
    return [files[int(i * step)] for i in range(count)]


def measure(gate: CodeGate, sample: int = SAMPLE_FILES) -> Magnitude:
    """Run the linters of the chain on a sample of the project's files and bandit on (up to `HIGH_SCAN_FILES` of) all of them; the files are read, never written."""
    root = gate.project.root
    files = python_files(root)
    result = Magnitude(files=len(files))
    for rel in sample_files(files, sample):
        checkpoint()
        text = _read(root / rel)
        if text is None:
            continue
        counted = False
        for adapter in gate.usable("lint", rel):
            if adapter.name == "ast_check":
                continue
            answer = gate.cached_lint(adapter, rel, text)
            if answer.unavailable:
                continue
            counted = True
            result.by_tool[adapter.name] += len(answer.findings)
        result.sampled += counted
    bandit = next((a for a in gate.usable("lint") if a.name == "bandit"), None)
    started = time.monotonic()
    for rel in files[:HIGH_SCAN_FILES] if bandit else []:
        if time.monotonic() - started > HIGH_SCAN_SECONDS:
            break
        checkpoint()
        text = _read(root / rel)
        result.scanned += 1
        if text is None or bandit is None:
            continue
        answer = gate.cached_lint(bandit, rel, text)
        result.high.extend(
            (rel, f.line, f.code, f.text)
            for f in answer.findings
            if f.code in HIGH_RULES
        )
    return result


def _read(path: Path) -> str | None:
    """Return the text of a file, or None when it cannot be read as text."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
