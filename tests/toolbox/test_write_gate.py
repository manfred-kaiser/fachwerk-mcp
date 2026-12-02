# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What the write gate does for the writing tools: all or nothing, only new errors block, a language server that is out is said so, removals are visible.

The chain is the real one (black, isort, the built-in lint, mypy before the write); the language server is the scripted fake (`tests/fixtures/fake_ty_server.py`) or absent.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING
from unittest import mock

import pytest

from fachwerk_mcp.code.adapter_base import StepResult
from fachwerk_mcp.code.adapters import MypyApi
from fachwerk_mcp.code.toolbox import ToolError
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp.hub import LspHub
from tests.lsp.support import fake_config, missing_server_hub, small_limits
from tests.toolbox.support_writing import (
    HEADLINE,
    WITH_MYPY,
    build_project,
    make_box,
    refusing_box,
    snapshot,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from tests.toolbox.support_writing import Box

BAD_RETURN = 'def bad() -> int:\n    return "no"\n'
OLD_ERROR = '"""Old."""\n\n\ndef old_error() -> int:\n    return "old"\n\n\ndef fine() -> int:\n    return 1\n'
UNAVAILABLE = "language-server checks unavailable"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return build_project(tmp_path / "shop", {"old.py": OLD_ERROR})


@pytest.fixture
def hubs() -> Iterator[list[LspHub]]:
    made: list[LspHub] = []
    yield made
    for hub in made:
        hub.close()


def read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


# -- all or nothing
def test_a_rename_that_one_file_cannot_take_writes_no_file(tmp_path: Path) -> None:
    root = build_project(tmp_path / "shop")
    box = refusing_box(root, "pkg/views.py", "make_slug")
    before = snapshot(root)
    answer = box.rename_symbol("slugify_title", "make_slug")
    assert answer.startswith(
        "Nothing was renamed (all or nothing), the checks refuse:\n"
    )
    assert "pkg/views.py" in answer
    assert "F821" in answer
    assert snapshot(root) == before
    assert (box.changes, box.history, box.version, box.told) == ([], [], 0, [])


def test_the_same_rename_goes_through_when_no_file_is_refused(tmp_path: Path) -> None:
    root = build_project(tmp_path / "shop")
    box = refusing_box(root, "pkg/views.py", "no-such-marker")
    answer = box.rename_symbol("slugify_title", "make_slug")
    assert answer.startswith("Renamed slugify_title -> make_slug:")
    assert [c.rel for c in box.changes] == [
        "pkg/services.py",
        "pkg/views.py",
        "tests/test_services.py",
    ]
    assert len(box.history) == 1, "one rename is one group for undo"


def test_a_write_that_the_gate_blocks_leaves_the_file_and_the_books_alone(
    root: Path,
) -> None:
    box = make_box(root)
    before = snapshot(root)
    with pytest.raises(ToolError, match="errors that would make the run fail"):
        box.add_code(
            "pkg/services.py",
            "def uses_nothing() -> int:\n    return missing_name\n",
            "",
            "after",
        )
    assert snapshot(root) == before
    assert (box.changes, box.history, box.version, box.told) == ([], [], 0, [])


# -- only new errors block
def test_a_new_type_error_is_refused_with_the_line_and_the_rule(root: Path) -> None:
    box = make_box(root, WITH_MYPY)
    before = snapshot(root)
    with pytest.raises(ToolError) as caught:
        box.add_code("pkg/services.py", BAD_RETURN, "", "after")
    message = str(caught.value)
    assert "Nothing was written: the new code has type errors (mypy)" in message
    assert "pkg/services.py:" in message
    assert "return-value" in message
    assert snapshot(root) == before
    assert box.gate.pending() == []


def test_every_writing_tool_is_held_to_it(root: Path) -> None:
    box = make_box(root, WITH_MYPY)
    before = snapshot(root)
    calls: tuple[Callable[[], str], ...] = (
        lambda: box.replace_symbol(
            "pkg/services.py",
            "slugify_title",
            "def slugify_title(title: str) -> str:\n    return len(title)\n",
        ),
        lambda: box.replace_in_symbol(
            "pkg/services.py",
            "slugify_title",
            '"-".join(title.lower().split())',
            "len(title)",
        ),
    )
    for call in calls:
        with pytest.raises(ToolError, match="type errors"):
            call()
        assert snapshot(root) == before


def test_an_old_error_in_the_file_does_not_block_another_change(root: Path) -> None:
    box = make_box(root, WITH_MYPY)
    answer = box.replace_symbol("old.py", "fine", "def fine() -> int:\n    return 2\n")
    assert answer.startswith("old.py written.")
    assert "return 2" in read(root, "old.py")


def test_an_old_error_that_moves_to_another_line_is_still_the_old_one(
    root: Path,
) -> None:
    box = make_box(root, WITH_MYPY)
    box.add_code("old.py", "def first() -> int:\n    return 0\n", "", "before")
    assert "def first" in read(root, "old.py")


def test_a_second_error_of_the_same_kind_is_new(root: Path) -> None:
    box = make_box(root, WITH_MYPY)
    with pytest.raises(ToolError, match="type errors"):
        box.add_code(
            "old.py", 'def old_error_two() -> int:\n    return "old"\n', "", "after"
        )


def test_the_report_counts_old_findings_on_the_changed_lines_and_does_not_list_them(
    root: Path,
) -> None:
    build_project(root, {"stale.py": "import os\n\n\ndef f() -> int:\n    return 1\n"})
    box = make_box(root)
    answer = box.replace_symbol("stale.py", "f", "def f() -> int:\n    return 3\n")
    assert "F401" not in answer, "the old unused import is not on a changed line"


def test_mode_off_checks_nothing_but_syntax_and_structure(root: Path) -> None:
    box = make_box(root, WITH_MYPY, mode="off")
    box.add_code("pkg/services.py", BAD_RETURN, "", "after")
    assert "def bad" in read(root, "pkg/services.py")
    with pytest.raises(ToolError, match="would not be valid Python"):
        box.write("pkg/services.py", "x = 1\n", "x = (\n")


def test_a_checker_that_does_not_answer_blocks_nothing_and_says_so(
    root: Path,
) -> None:
    box = make_box(root, WITH_MYPY)
    silent = StepResult(
        notice="mypy was stopped after 120 s (time limit); the check is missing."
    )
    with mock.patch.object(MypyApi, "check", return_value=silent):
        answer = box.add_code("pkg/services.py", BAD_RETURN, "", "after")
    assert "time limit" in answer
    assert "def bad" in read(root, "pkg/services.py")


# -- the language server is out
def test_without_a_language_server_the_report_says_so_and_mypy_still_blocks(
    root: Path,
) -> None:
    box = make_box(root, (*WITH_MYPY, "ty_lsp"))
    answer = box.replace_symbol("old.py", "fine", "def fine() -> int:\n    return 2\n")
    assert f"{UNAVAILABLE}: no language-server access" in answer
    assert "types: 0 open (mypy)" in answer
    with pytest.raises(ToolError, match=r"type errors \(mypy\)"):
        box.add_code("pkg/services.py", BAD_RETURN, "", "after")


def test_a_server_that_is_not_installed_is_named_in_every_write_report(
    root: Path, hubs: list[LspHub]
) -> None:
    hubs.append(missing_server_hub(lambda _root: sys.executable))
    box = make_box(root, (*WITH_MYPY, "ty_lsp"), hub=hubs[0])
    first = box.replace_symbol("old.py", "fine", "def fine() -> int:\n    return 2\n")
    second = box.replace_symbol("old.py", "fine", "def fine() -> int:\n    return 3\n")
    for answer in (first, second):
        assert (
            f"{UNAVAILABLE}: ty the program `ty-for-the-test` was not found" in answer
        )
        assert "types of the language server: not checked" in answer
    with pytest.raises(ToolError, match=r"type errors \(mypy\)"):
        box.add_code("pkg/services.py", BAD_RETURN, "", "after")


def test_a_server_that_keeps_crashing_degrades_and_the_writes_go_on(
    root: Path, hubs: list[LspHub]
) -> None:
    config = {
        "ty": fake_config(
            "ty", "types", source=lsp_config.SOURCE_BUNDLED, FAKE_CRASH_ON="old.py"
        )
    }
    hubs.append(
        LspHub(
            config,
            limits=small_limits(),
            python_for=lambda _root: sys.executable,
            tick_seconds=3600,
        )
    )
    box = make_box(root, (*WITH_MYPY, "ty_lsp"), hub=hubs[0])
    answers = [
        box.replace_symbol(
            "old.py", "fine", f"def fine() -> int:\n    return {number}\n"
        )
        for number in (2, 3, 4)
    ]
    for answer in answers:
        assert answer.startswith("old.py written.")
        assert UNAVAILABLE in answer
        assert "types of the language server: not checked" in answer
    assert "return 4" in read(root, "old.py")
    with pytest.raises(ToolError, match=r"type errors \(mypy\)"):
        box.add_code("old.py", 'def again() -> int:\n    return "x"\n', "", "after")


# -- removals are visible
def test_a_replace_that_drops_members_names_them(root: Path) -> None:
    box = make_box(root)
    answer = box.replace_symbol(
        "pkg/models.py",
        "Article",
        'class Article:\n    """An article of the shop."""\n\n    def __init__(self, title: str) -> None:\n        """Create the article."""\n        self.title = title\n',
    )
    assert answer.startswith("pkg/models.py written.")
    removed = next(
        line for line in answer.splitlines() if line.startswith("Removed, not just")
    )
    assert "Article.headline" in removed
    assert "Article.publish" in removed
    assert "deleting code is not a fix for a rule violation" in answer
    assert "lines removed" in answer


def test_a_finding_that_went_away_only_with_its_deleted_line_is_named(
    root: Path,
) -> None:
    build_project(
        root,
        {"quiet.py": "def f() -> int:\n    import json\n    return 1\n"},
    )
    box = make_box(root)
    answer = box.replace_symbol("quiet.py", "f", "def f() -> int:\n    return 1\n")
    assert (
        "Earlier findings that are gone only because their lines were deleted" in answer
    )
    assert "F401 line 2" in answer


def test_deleted_lines_without_a_removed_definition_are_counted(root: Path) -> None:
    long_body = "".join(f"    total += {n}\n" for n in range(14))
    build_project(
        root,
        {
            "long.py": f"def total() -> int:\n    total = 0\n{long_body}    return total\n"
        },
    )
    box = make_box(root)
    answer = box.replace_symbol(
        "long.py", "total", "def total() -> int:\n    return 0\n"
    )
    assert "Deleted code: 16 lines removed, 1 added." in answer
    assert "Removed, not just changed" not in answer


def test_a_change_that_deletes_nothing_has_no_removal_line(root: Path) -> None:
    box = make_box(root)
    answer = box.replace_symbol("pkg/models.py", "Article.headline", HEADLINE)
    assert "Removed" not in answer
    assert "Deleted code" not in answer


def test_a_rename_does_not_report_the_old_name_as_removed(tmp_path: Path) -> None:
    root = build_project(tmp_path / "shop")
    box: Box = make_box(root)
    answer = box.rename_symbol("slugify_title", "make_slug")
    assert "Removed, not just changed" not in answer
    assert "make_slug" in read(root, "pkg/services.py")
