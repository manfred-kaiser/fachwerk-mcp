# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`undo_changes`, `delete_symbol` and `delete_file`: what a deletion refuses, what it reports afterwards and how it is taken back."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import ToolError, deleting
from fachwerk_mcp.code.toolbox.constants import MAX_HISTORY, STILL_FILES
from tests.support.projects import write_files
from tests.toolbox.support_repo_tools import build, text_of

if TYPE_CHECKING:
    from pathlib import Path

    from tests.toolbox.support_repo_tools import Harness

STEPS = (
    '"""Steps."""\n\n\nclass Steps:\n    """Steps."""\n\n'
    '    def first(self) -> int:\n        """One."""\n        return 1\n\n'
    '    def second(self) -> int:\n        """Two."""\n        return self.first() + 1\n'
)


def user(
    number: int, name: str = "slugify_title", module: str = "shop.services"
) -> str:
    """Return a module that imports `name` and uses it."""
    return (
        f'"""User {number}."""\n\nfrom {module} import {name}\n\nVALUE = {name}("a")\n'
    )


@pytest.fixture
def box(tmp_path: Path) -> Harness:
    """Return a toolbox on the sample project."""
    return build(tmp_path / "proj")


# -- undo_changes
def test_there_is_nothing_to_undo_at_the_start(box: Harness) -> None:
    assert box.undo_changes().startswith("There is nothing to undo.")


def test_undo_takes_back_a_change(box: Harness) -> None:
    original = text_of(box, "shop/services.py")
    box.delete_symbol("shop/services.py", "count_by_author")
    assert "count_by_author" not in text_of(box, "shop/services.py")
    assert box.undo_changes() == "Undone: shop/services.py."
    assert text_of(box, "shop/services.py") == original
    assert box.undo_changes().startswith("There is nothing to undo.")
    assert box.changes[-1].summary == "undone: shop/services.py"


def test_undo_takes_back_several_changes_newest_first(box: Harness) -> None:
    original = text_of(box, "shop/services.py")
    box.delete_symbol("shop/services.py", "count_by_author")
    box.delete_symbol("shop/services.py", "slugify_title", force=True)
    assert box.undo_changes(count=2) == "Undone: shop/services.py."
    assert text_of(box, "shop/services.py") == original
    assert not box.history


def test_the_number_of_undone_changes_is_kept_between_one_and_ten(box: Harness) -> None:
    for number in range(deleting.MAX_UNDO + 2):
        write_files(box.root, {f"shop/f{number}.py": "X = 1\n"})
        box.delete_file(f"shop/f{number}.py")
    assert box.undo_changes(count=99).count("shop/f") == deleting.MAX_UNDO
    assert len(box.history) == 2
    assert box.undo_changes(count=0) == "Undone: shop/f1.py."
    assert len(box.history) == 1


def test_undo_leaves_a_file_alone_that_changed_meanwhile(box: Harness) -> None:
    box.delete_symbol("shop/services.py", "count_by_author")
    path = box.root / "shop" / "services.py"
    path.write_text(
        path.read_text(encoding="utf-8") + "\n# edited elsewhere\n", encoding="utf-8"
    )
    answer = box.undo_changes()
    assert answer.startswith("Not undone: shop/services.py was changed differently")
    assert "Nothing of this change was touched." in answer
    assert "# edited elsewhere" in text_of(box, "shop/services.py")
    assert box.history


def test_a_change_that_cannot_be_undone_names_what_was_undone_before(
    box: Harness,
) -> None:
    box.delete_symbol("shop/services.py", "count_by_author")
    box.delete_file("shop/views.py")
    (box.root / "shop" / "services.py").write_text("X = 1\n", encoding="utf-8")
    write_files(box.root, {"shop/views.py": "# a new file\n"})
    answer = box.undo_changes(count=2)
    assert answer.startswith("Not undone: shop/views.py was changed differently")
    (box.root / "shop" / "views.py").unlink()
    answer = box.undo_changes(count=2)
    assert answer.startswith("Undone: shop/views.py. Not undone: shop/services.py")


def test_undo_brings_a_deleted_file_back_and_tells_the_servers(box: Harness) -> None:
    box.delete_file("shop/services.py")
    box.told.clear()
    assert box.undo_changes() == "Undone: shop/services.py."
    assert (box.root / "shop" / "services.py").is_file()
    assert box.told == [(["shop/services.py"], True, False)]
    assert "shop/services.py" in box.index.files


def test_undo_removes_a_file_that_the_change_created(box: Harness) -> None:
    box.history.append([("shop/new.py", None, "NEW = 1\n")])
    write_files(box.root, {"shop/new.py": "NEW = 1\n"})
    box.told.clear()
    assert box.undo_changes() == "Undone: shop/new.py."
    assert not (box.root / "shop" / "new.py").exists()
    assert box.told == [(["shop/new.py"], False, True)]


def test_the_history_keeps_only_the_newest_groups(box: Harness) -> None:
    for number in range(MAX_HISTORY + 5):
        write_files(box.root, {f"shop/f{number}.py": "X = 1\n"})
        box.delete_file(f"shop/f{number}.py")
    assert len(box.history) == MAX_HISTORY


# -- delete_symbol
def test_delete_symbol_removes_the_definition_and_names_the_users(box: Harness) -> None:
    text = box.delete_symbol("shop/services.py", "published_titles", force=True)
    assert "def published_titles" not in text_of(box, "shop/services.py")
    assert text.startswith("shop/services.py written.")
    assert "the name published_titles also occurs in 2 places in 1 files" in text
    assert "shop/views.py:3, 8" in text
    assert "shop/views.py:3: published_titles no longer exists in shop.services" in text
    assert box.undo_changes() == "Undone: shop/services.py."
    assert "def published_titles" in text_of(box, "shop/services.py")


def test_delete_symbol_refuses_while_the_definition_is_used(box: Harness) -> None:
    before = text_of(box, "shop/services.py")
    text = box.delete_symbol("shop/services.py", "published_titles")
    assert "published_titles is still used in 2 places; nothing was deleted." in text
    assert "set force=true" in text
    assert "shop/views.py:8" in text
    assert text_of(box, "shop/services.py") == before
    assert not box.history


def test_delete_symbol_deletes_an_unused_definition_without_force(box: Harness) -> None:
    text = box.delete_symbol("shop/services.py", "count_by_author")
    assert "nothing was deleted" not in text
    assert "def count_by_author" not in text_of(box, "shop/services.py")
    assert "Imports checked in 2 files: all fit." in text


def test_a_name_that_is_not_there_is_reported(box: Harness) -> None:
    assert box.delete_symbol("shop/services.py", "nope") == (
        "nope not found in shop/services.py. code_read shop/services.py shows the names. Nothing was written."
    )


def test_delete_symbol_takes_a_module_variable(box: Harness) -> None:
    write_files(box.root, {"shop/consts.py": "LIMIT = 3\nOTHER = 4\n"})
    box.index.refresh("shop/consts.py")
    box.delete_symbol("shop/consts.py", "LIMIT")
    assert text_of(box, "shop/consts.py") == "OTHER = 4\n"


def test_delete_symbol_lists_every_use_with_the_lines_after_the_change(
    box: Harness,
) -> None:
    write_files(
        box.root,
        {
            "shop/steps.py": STEPS,
            **{f"shop/user{n}.py": user(n, "Steps", "shop.steps") for n in range(7)},
        },
    )
    for number in range(7):
        path = box.root / f"shop/user{number}.py"
        path.write_text(
            path.read_text(encoding="utf-8").replace('Steps("a")', "Steps().first()"),
            encoding="utf-8",
        )
    box.index.build()
    text = box.delete_symbol("shop/steps.py", "Steps.first", force=True)
    rows = text_of(box, "shop/steps.py").splitlines()
    line = next(n for n, row in enumerate(rows, start=1) if "self.first()" in row)
    assert line < 13
    assert f"shop/steps.py:{line};" in text
    assert "in 8 files" in text
    assert "shop/user6.py:5" in text


def test_more_files_than_listed_are_counted(box: Harness) -> None:
    count = STILL_FILES + 4
    write_files(
        box.root, {f"shop/u{n:02}.py": user(n, "count_by_author") for n in range(count)}
    )
    box.index.build()
    text = box.delete_symbol("shop/services.py", "count_by_author", force=True)
    assert f"also occurs in {count * 2} places in {count} files" in text
    assert (
        "plus 4 more files (all with code_read count_by_author and view=refs)" in text
    )


def test_delete_symbol_ignores_the_uses_inside_the_deleted_lines(box: Harness) -> None:
    write_files(
        box.root,
        {
            "shop/loop.py": '"""Loop."""\n\n\ndef again(n: int) -> int:\n    """Recurse."""\n    return again(n - 1) if n else 0\n'
        },
    )
    box.index.refresh("shop/loop.py")
    box.delete_symbol("shop/loop.py", "again")
    assert "def again" not in text_of(box, "shop/loop.py")


def test_many_uses_are_listed_up_to_a_limit(box: Harness) -> None:
    write_files(
        box.root, {f"shop/u{n}.py": user(n) for n in range(deleting.BLOCKERS_SHOWN + 3)}
    )
    box.index.build()
    text = box.delete_symbol("shop/services.py", "slugify_title")
    total = int(text.split("still used in ")[1].split(" places")[0])
    assert f"(and {total - deleting.BLOCKERS_SHOWN} more)" in text
    assert len(text.splitlines()) == deleting.BLOCKERS_SHOWN + 2


def test_delete_symbol_understands_only_python(box: Harness) -> None:
    write_files(box.root, {"README.md": "# Title\n"})
    with pytest.raises(ToolError, match="delete_symbol understands only Python files"):
        box.delete_symbol("README.md", "Title")


def test_a_deleted_method_does_not_check_the_imports_of_the_module(
    box: Harness,
) -> None:
    write_files(box.root, {"shop/steps.py": STEPS})
    box.index.refresh("shop/steps.py")
    text = box.delete_symbol("shop/steps.py", "Steps.second")
    assert "Imports checked" not in text


# -- delete_file
def test_delete_file_names_the_importers_and_undo_brings_it_back(box: Harness) -> None:
    text = box.delete_file("shop/services.py")
    assert not (box.root / "shop" / "services.py").exists()
    assert text.startswith("shop/services.py deleted.\nWarning: imported by 2 files: ")
    assert "shop/views.py" in text
    assert "shop/views.py:3: module shop.services no longer exists" in text
    assert box.version == 1
    assert box.changes[-1].summary == "deleted: shop/services.py"
    assert box.told == [(["shop/services.py"], False, True)]
    assert "shop/services.py" not in box.index.files
    assert box.undo_changes() == "Undone: shop/services.py."
    assert (box.root / "shop" / "services.py").exists()


def test_delete_file_names_all_importers_and_the_broken_imports(box: Harness) -> None:
    write_files(box.root, {f"shop/user{n}.py": user(n) for n in range(8)})
    box.index.build()
    text = box.delete_file("shop/services.py")
    assert "imported by 10 files" in text
    assert "shop/user7.py:3: module shop.services no longer exists" in text


def test_delete_file_shortens_long_lists(
    box: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_files(box.root, {f"shop/u{n:02}.py": user(n) for n in range(STILL_FILES + 3)})
    box.index.build()
    monkeypatch.setattr(deleting, "IMPORT_CHECK_FILES", 5)
    monkeypatch.setattr(deleting, "IMPORT_PROBLEMS_SHOWN", 2)
    text = box.delete_file("shop/services.py")
    assert f"imported by {STILL_FILES + 5} files" in text
    assert "(+5 more). Check or adapt." in text
    assert "Imports checked in 5 files: 5 broken (by name, not type checked):" in text
    assert "  (+3 more)" in text
    assert f"  {STILL_FILES + 5 - 5} more files not checked." in text


def test_a_file_nobody_imports_is_just_deleted(box: Harness) -> None:
    write_files(box.root, {"scratch.py": "text = 1\n"})
    assert box.delete_file("scratch.py") == "scratch.py deleted."
    assert box.history == [[("scratch.py", "text = 1\n", None)]]


@pytest.mark.parametrize("rel", ["notes.txt", "docs/guide.md", "config.toml", "run.sh"])
def test_delete_file_deletes_only_python_files(box: Harness, rel: str) -> None:
    write_files(box.root, {rel: "text\n"})
    with pytest.raises(ToolError, match="delete_file changes only Python files"):
        box.delete_file(rel)
    assert (box.root / rel).read_text(encoding="utf-8") == "text\n"
    assert box.history == []
    assert box.version == 0
    assert not box.changes


def test_delete_file_checks_the_place_and_secrets_before_the_ending(
    box: Harness,
) -> None:
    write_files(box.root, {".env": "KEY=1\n"})
    with pytest.raises(ToolError, match="looks like a secret"):
        box.delete_file(".env")
    with pytest.raises(ToolError, match="outside the project"):
        box.delete_file("../x.sh")
    with pytest.raises(ToolError, match="reserved"):
        box.delete_file(".git/config")
    assert (box.root / ".env").is_file()


def test_delete_file_refuses_folders_and_missing_files(box: Harness) -> None:
    assert box.delete_file("shop").startswith(
        "shop is a folder; folders are not deleted."
    )
    assert box.delete_file("shop/nope.py") == (
        "shop/nope.py does not exist. Nothing was changed. code_read of a folder shows the existing paths."
    )
    assert (box.root / "shop").is_dir()
    assert not box.history


def test_delete_file_never_touches_a_secret(tmp_path: Path) -> None:
    box = build(tmp_path / "proj", {".env": "SECRET_KEY=abc\n"})
    with pytest.raises(ToolError, match="looks like a secret"):
        box.delete_file(".env")
    assert (box.root / ".env").exists()


def test_delete_file_stays_inside_the_project(box: Harness) -> None:
    with pytest.raises(ToolError):
        box.delete_file("../outside.py")


# -- delete_symbol keeps the usual blank lines
GAPS = (
    '"""Gaps."""\n\nLIMIT = 3\n\n\n'
    "def one() -> int:\n    return 1\n\n\n"
    "# the second\n@staticmethod\ndef two() -> int:\n    return 2\n\n\n"
    "def three() -> int:\n    return 3\n\n\n"
    "class Box:\n    def a(self) -> int:\n        return 1\n\n"
    "    def b(self) -> int:\n        return 2\n\n"
    "    def c(self) -> int:\n        return 3\n\n\n"
    "def last() -> int:\n    return 9\n"
)


def after_deleting(box: Harness, symbol: str) -> str:
    """Write the gap sample, delete `symbol` and return the file."""
    write_files(box.root, {"shop/gaps.py": GAPS})
    box.index.refresh("shop/gaps.py")
    box.delete_symbol("shop/gaps.py", symbol, force=True)
    return text_of(box, "shop/gaps.py")


@pytest.mark.parametrize(
    ("symbol", "gone", "kept"),
    [
        ("one", "def one", "LIMIT = 3\n\n\n# the second\n@staticmethod\ndef two"),
        ("two", "the second", "return 1\n\n\ndef three"),
        ("three", "def three", "return 2\n\n\nclass Box"),
        ("Box.a", "def a(", "class Box:\n    def b(self) -> int:"),
        ("Box.b", "def b(", "return 1\n\n    def c(self)"),
        ("Box.c", "def c(", "return 2\n\n\ndef last"),
        ("Box", "class Box", "return 3\n\n\ndef last"),
    ],
)
def test_delete_symbol_leaves_the_usual_blank_lines(
    box: Harness, symbol: str, gone: str, kept: str
) -> None:
    written = after_deleting(box, symbol)
    assert gone not in written
    assert kept in written
    assert "\n\n\n\n" not in written


def test_delete_symbol_at_the_end_of_the_file_leaves_no_blank_lines(
    box: Harness,
) -> None:
    written = after_deleting(box, "last")
    assert written.endswith("        return 3\n")


def test_delete_symbol_at_the_start_of_the_file_leaves_no_blank_lines(
    box: Harness,
) -> None:
    write_files(
        box.root, {"shop/head.py": "def a() -> int:\n    return 1\n\n\nX = 2\n"}
    )
    box.index.refresh("shop/head.py")
    box.delete_symbol("shop/head.py", "a", force=True)
    assert text_of(box, "shop/head.py") == "X = 2\n"
