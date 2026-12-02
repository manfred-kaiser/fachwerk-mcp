# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Code actions that only silence a finding are never offered and never applied.

A coding agent that is told about an error must fix the code, not hide the message. Language servers offer "ignore" actions as quick fixes
(`# type: ignore`, `# ty: ignore[rule]`, `# noqa: E501`, `# ruff: noqa`); this module recognises them in two ways, either of which is enough to refuse an action:

- by what it does: the text after the edits differs from the text before only by added suppression comments (whole lines of them, or the end of a line);
- by what it says: the title starts like an "ignore", "disable" or "suppress" action (`Disable for this line`, `Ignore ... for this line`).

The check is deliberately strict: an action that is no suppression but is refused costs one fix the agent can make by hand; a suppression that gets through
costs a hidden error.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from fachwerk_mcp.lsp.positions import apply_edits

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fachwerk_mcp.lsp.models import CodeAction, WorkspaceEdit

#: the comments that silence a checker (the usual ones of the Python tools)
SUPPRESSION_COMMENT = re.compile(
    r"#\s*(?:type:\s*ignore|ty:\s*ignore|pyright:\s*(?:ignore|basic|strict)|mypy:\s*ignore|noqa|ruff:\s*(?:noqa|isort:\s*skip)|isort:\s*skip|pylint:\s*(?:disable|skip-file)|flake8:\s*noqa|fmt:\s*(?:off|skip)|nosec|pragma:\s*no\s*cover)",
    re.IGNORECASE,
)
#: titles of actions that silence a finding
SUPPRESSION_TITLE = re.compile(
    r"^\s*(?:\w+:\s*)?(?:disable|ignore|suppress|silence|add\s+(?:a\s+)?`?#?\s*(?:noqa|type:\s*ignore|ty:\s*ignore)|noqa)\b",
    re.IGNORECASE,
)


def suppression_title(title: str) -> bool:
    """Tell whether the title of a code action says it silences a finding."""
    return bool(SUPPRESSION_TITLE.match(title))


def _strip_suppressions(line: str) -> str:
    """Return a line without a trailing suppression comment (and the blanks before it)."""
    match = SUPPRESSION_COMMENT.search(line)
    if match is None:
        return line
    return line[: match.start()].rstrip()


def _suppression_length(text: str) -> int:
    """Return how much of a text is suppression comments (from the marker to the end of its line)."""
    total = 0
    for line in text.split("\n"):
        match = SUPPRESSION_COMMENT.search(line)
        if match is not None:
            total += len(line) - match.start()
    return total


def _without_suppressions(text: str) -> str:
    """Return a text without its suppression comments: lines that were only such a comment vanish, trailing blank lines are not counted."""
    kept = []
    for line in text.split("\n"):
        bare = _strip_suppressions(line)
        if line.strip() and not bare.strip():
            continue
        kept.append(bare)
    return "\n".join(kept).rstrip("\n")


def adds_only_suppressions(before: str, after: str) -> bool:
    """Tell whether `after` differs from `before` only by added suppression comments: whole lines that are such comments, or comments added to a line.

    Without its suppression comments the text is the same, and there is more of them than before. Removing a suppression (an unused `# noqa`) is a real fix
    and does not count.
    """
    if before == after:
        return False
    return _without_suppressions(before) == _without_suppressions(
        after
    ) and _suppression_length(after) > _suppression_length(before)


def edit_is_suppression(edit: WorkspaceEdit, texts: Mapping[str, str]) -> bool:
    """Tell whether applying a workspace edit to the texts only adds suppression comments (file operations make it a real change)."""
    if edit.operations or not edit.files:
        return False
    for file in edit.files:
        before = texts.get(file.path)
        if before is None:
            return False
        if not adds_only_suppressions(before, apply_edits(before, file.edits)):
            return False
    return True


def is_suppression(action: CodeAction, texts: Mapping[str, str]) -> bool:
    """Tell whether a code action only silences a finding (by its title or by its edit)."""
    return suppression_title(action.title) or edit_is_suppression(action.edit, texts)


def drop_suppressions(
    actions: list[CodeAction], texts: Mapping[str, str]
) -> list[CodeAction]:
    """Return the actions that are not suppressions."""
    return [action for action in actions if not is_suppression(action, texts)]
