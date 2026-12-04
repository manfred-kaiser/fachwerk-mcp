# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""A finding of a check (where, which rule, what) and the comparison of findings before and after a change."""

from __future__ import annotations

from dataclasses import dataclass

#: the files the Python tools (index, syntax tree, type server) understand
PYTHON_SUFFIXES = (".py", ".pyi")


@dataclass(frozen=True)
class Finding:
    """One finding: where, which tool, which rule, how serious, what, and of which class (`syntax`, `name`, `lint`, `chain`, `security`, `type`).

    `path` is the file when it is not the one that was checked.
    """

    line: int
    code: str
    text: str
    level: str = "lint"
    col: int = 0
    source: str = ""
    severity: str = "error"
    fix: str = ""
    path: str = ""

    def key(self) -> tuple[str, str]:
        """Return what identifies the finding without its position (to tell new findings from old ones)."""
        return self.code, f"{self.path}: {self.text}" if self.path else self.text

    def dedupe_key(self) -> tuple[int, str]:
        """Return what makes two reports of the same problem one."""
        return self.line, self.code or self.text[:40]


def short_message(text: str, limit: int = 300) -> str:
    """Return the first line of a message (a language server adds detail lines after it) in one line, cut at a word and marked with `...` when it is longer than `limit`."""
    first = next((line for line in text.splitlines() if line.strip()), "")
    flat = " ".join(first.split())
    if len(flat) <= limit:
        return flat
    cut = flat[: limit - 3]
    if " " in cut and flat[limit - 3] != " ":
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + "..."


def new_findings(found: list[Finding], old: list[Finding]) -> list[Finding]:
    """Return the findings of `found` that `old` does not have (same rule and message, position ignored; a second one of the same kind is new)."""
    left = [f.key() for f in old]
    new: list[Finding] = []
    for finding in found:
        if finding.key() in left:
            left.remove(finding.key())  # there before: not the fault of this change
        else:
            new.append(finding)
    return new
