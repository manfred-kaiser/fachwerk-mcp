# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Code actions that only silence a finding are recognised, by what they do and by what they say."""

from __future__ import annotations

import pytest

from fachwerk_mcp.lsp.models import (
    CodeAction,
    FileEdit,
    Position,
    Range,
    TextEdit,
    WorkspaceEdit,
)
from fachwerk_mcp.lsp.suppress import (
    adds_only_suppressions,
    drop_suppressions,
    is_suppression,
    suppression_title,
)

TEXT = "import os\nvalue: int = 'x'\n"


def action(title: str, *edits: TextEdit, path: str = "m.py") -> CodeAction:
    return CodeAction(title, "quickfix", WorkspaceEdit((FileEdit(path, tuple(edits)),)))


def insert(line: int, column: int, text: str) -> TextEdit:
    here = Position(line, column)
    return TextEdit(Range(here, here), text)


@pytest.mark.parametrize(
    "title",
    [
        "Disable for this line",
        "Ruff: Disable for this line",
        "Ignore `invalid-assignment` for this line",
        "Ignore all rules for this file",
        "Suppress the error",
        "Add `# noqa` comment",
        "Add `# type: ignore`",
        "noqa: F401",
    ],
)
def test_titles_of_suppressions(title: str) -> None:
    assert suppression_title(title)


@pytest.mark.parametrize(
    "title",
    [
        "Remove unused import",
        "Organize imports",
        "Fix all auto-fixable problems",
        "Rename to snake case",
    ],
)
def test_titles_of_real_fixes(title: str) -> None:
    assert not suppression_title(title)


@pytest.mark.parametrize(
    "comment",
    [
        "  # type: ignore",
        "  # type: ignore[assignment]",
        "  # ty: ignore[invalid-assignment]",
        "  # noqa",
        "  # noqa: F401, E501",
        "  # pyright: ignore",
        "  # pylint: disable=unused-import",
    ],
)
def test_an_edit_that_only_adds_a_comment_is_a_suppression_whatever_its_title(
    comment: str,
) -> None:
    quiet = action("Make it better", insert(2, 99, comment))
    assert is_suppression(quiet, {"m.py": TEXT})


def test_a_whole_line_of_suppression_is_one_too() -> None:
    assert is_suppression(action("Fix", insert(1, 1, "# ruff: noqa\n")), {"m.py": TEXT})
    assert is_suppression(
        action("Fix", insert(1, 1, "# type: ignore\n")), {"m.py": TEXT}
    )


def test_real_edits_are_no_suppression() -> None:
    remove = action(
        "Remove unused import", TextEdit(Range(Position(1, 1), Position(2, 1)), "")
    )
    assert not is_suppression(remove, {"m.py": TEXT})


def test_removing_a_suppression_is_a_real_fix() -> None:
    before = "import os  # noqa: F401\n"
    after = "import os\n"
    assert not adds_only_suppressions(before, after)
    unused = action(
        "Remove unused `noqa` directive",
        TextEdit(Range(Position(1, 10), Position(1, 24)), ""),
    )
    assert not is_suppression(unused, {"m.py": before})


def test_a_real_change_next_to_a_suppression_is_a_real_change() -> None:
    both = action(
        "Fix",
        insert(2, 99, "  # noqa"),
        TextEdit(Range(Position(1, 1), Position(1, 7)), "import sys"),
    )
    assert not is_suppression(both, {"m.py": TEXT})


def test_an_edit_that_changes_nothing_is_not_called_a_suppression() -> None:
    assert not adds_only_suppressions(TEXT, TEXT)


def test_file_operations_and_unknown_files_are_never_called_suppressions() -> None:
    unknown = action("Fix", insert(2, 99, "  # noqa"), path="other.py")
    assert not is_suppression(unknown, {"m.py": TEXT})


def test_drop_suppressions_keeps_the_real_actions() -> None:
    actions = [
        action("Ignore `x` for this line", insert(2, 99, "  # ty: ignore[x]")),
        action(
            "Remove unused import", TextEdit(Range(Position(1, 1), Position(2, 1)), "")
        ),
        action("Quiet", insert(2, 99, "  # type: ignore")),
    ]
    assert [a.title for a in drop_suppressions(actions, {"m.py": TEXT})] == [
        "Remove unused import"
    ]
