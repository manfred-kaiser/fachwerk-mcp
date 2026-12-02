# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The memories of the code tools: notes in a state directory, never in the project."""

from __future__ import annotations

import shutil
import time
from functools import partial
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import memory
from fachwerk_mcp.code.memory import MemoryRequestError, MemoryStore

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class Case:
    """Two project state directories, one shared directory and a project folder, below a temporary folder."""

    def __init__(self, base: Path) -> None:
        """Create the folders below `base`."""
        self.dir = base.resolve()
        self.state = self.dir / "state" / "a"
        self.other_state = self.dir / "state" / "b"
        self.shared = self.dir / "state" / "shared"
        self.root = self.dir / "work" / "app"
        self.root.mkdir(parents=True)
        self.store = MemoryStore(self.state, self.shared)

    @property
    def folder(self) -> Path:
        """The memory folder of the first project."""
        return self.state / memory.FOLDER

    def refused(self, call: Callable[[], object], *needles: str) -> None:
        """Check that the call is refused and the message holds every needle."""
        with pytest.raises(MemoryRequestError) as caught:
            call()
        for needle in needles:
            assert needle in str(caught.value)


@pytest.fixture
def case(tmp_path: Path) -> Case:
    return Case(tmp_path)


def test_write_read_list_delete(case: Case) -> None:
    store = case.store
    assert "Saved" in store.write("tests", "Test command: pytest\n")
    assert store.read("tests") == "Test command: pytest\n"
    assert [e.name for e in store.listing()] == ["tests"]
    assert "Replaced" in store.write("tests", "new\n")
    assert store.read("tests") == "new\n"
    assert "Removed" in store.delete("tests")
    assert store.listing() == []


def test_the_entry_line_names_size_and_day(case: Case) -> None:
    case.store.write("style", "x" * 12)
    (entry,) = case.store.listing()
    assert entry.chars == 12
    day = time.strftime("%Y-%m-%d", time.localtime(entry.modified))
    assert entry.line() == f"style (12 characters, {day})"


def test_edit_replaces_one_place_exactly(case: Case) -> None:
    store = case.store
    store.write("style", "line length 88\nlanguage English\n")
    store.edit("style", "88", "100")
    assert store.read("style") == "line length 100\nlanguage English\n"
    case.refused(lambda: store.edit("style", "not there", "x"), "does not occur")
    case.refused(lambda: store.edit("style", "", "x"), "does not occur")
    store.write("two", "a a\n")
    case.refused(lambda: store.edit("two", "a", "b"), "2 times")


def test_a_missing_memory_points_to_the_listing(case: Case) -> None:
    case.refused(lambda: case.store.read("nothing"), "memory_list")
    case.refused(lambda: case.store.delete("nothing"), "No memory")


def test_global_memories_are_shared_by_all_projects(case: Case) -> None:
    case.store.write("global/preferences", "short answers\n")
    case.store.write("local", "only here\n")
    other = MemoryStore(case.other_state, case.shared)
    assert other.read("global/preferences") == "short answers\n"
    assert [e.name for e in other.listing()] == ["global/preferences"]
    assert sorted(e.name for e in case.store.listing()) == [
        "global/preferences",
        "local",
    ]


def test_global_memories_can_be_edited_and_deleted(case: Case) -> None:
    case.store.write("global/g", "one\n")
    case.store.edit("global/g", "one", "two")
    assert case.store.read("global/g") == "two\n"
    case.store.delete("global/g")
    assert case.store.listing() == []


def test_without_a_shared_directory_global_names_are_refused(case: Case) -> None:
    store = MemoryStore(case.state)
    case.refused(lambda: store.write("global/x", "y"), "not available")
    case.refused(lambda: store.read("global/x"), "not available")
    store.write("x", "y")
    assert [e.name for e in store.listing()] == ["x"]


def test_projects_with_different_state_directories_do_not_mix(case: Case) -> None:
    case.store.write("note", "from a\n")
    other = MemoryStore(case.other_state, case.shared)
    case.refused(lambda: other.read("note"), "No memory")


def test_the_name_global_alone_is_a_project_memory(case: Case) -> None:
    case.store.write("global", "plain\n")
    assert [e.name for e in case.store.listing()] == ["global"]


def test_names_cannot_leave_the_folder(case: Case) -> None:
    for bad in ("../x", "a/b", "A", "", ".x", "x" * 65, "global/../x", "x y"):
        case.refused(partial(case.store.write, bad, "text"), "Invalid name")
    assert not case.state.exists()


def test_the_longest_name_is_allowed(case: Case) -> None:
    case.store.write("x" * 64, "text")


def test_limits(case: Case) -> None:
    store = case.store
    case.refused(
        lambda: store.write("big", "x" * (memory.MAX_CHARS + 1)),
        "are allowed",
    )
    store.write("full", "x" * memory.MAX_CHARS)
    case.refused(lambda: store.write("empty", "  \n"), "empty")
    store.delete("full")
    for number in range(memory.MAX_FILES):
        store.write(f"n{number}", "x")
    case.refused(lambda: store.write("toomany", "x"), "memory_delete")
    store.write("n0", "replacing still works")
    store.write("global/free", "the other scope has its own limit")


@pytest.mark.parametrize(
    "sample",
    [
        "-----BEGIN OPENSSH PRIVATE KEY-----\nabc",
        "Token: fwm_abcdefghijklmnop0123456789",
        "password = hunter2hunter2",
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
        "key sk-abcdefghijklmnopqrstuvwxyz0123",
        "AKIAABCDEFGHIJKLMNOP",
        "ghp_abcdefghijklmnopqrstuvwxyz",
        "xoxb-1234567890-abcdef",
        "eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0NTY3ODkw",
    ],
)
def test_secrets_are_refused(case: Case, sample: str) -> None:
    case.refused(
        lambda: case.store.write("secret", "Note\n" + sample),
        "Line 2",
        "secret",
    )
    assert case.store.listing() == []


def test_ordinary_text_with_the_word_token_is_fine(case: Case) -> None:
    case.store.write(
        "fine",
        "The token is created in the settings.\nThe index lives in the cache.\n",
    )
    assert memory.secret_line("nothing special\n") == 0
    assert memory.secret_line("a\nsecret = abcdefgh\n") == 2


def test_modes_and_no_temporary_file_is_left(case: Case) -> None:
    case.store.write("mode", "x")
    assert case.folder.stat().st_mode & 0o777 == 0o700
    assert (case.folder / "mode.md").stat().st_mode & 0o777 == 0o600
    assert [p.name for p in case.folder.iterdir()] == ["mode.md"]


def test_nothing_is_written_into_the_project(case: Case) -> None:
    case.store.write("x", "y")
    assert not list(case.root.iterdir())


def test_a_link_in_place_of_the_folder_is_refused(case: Case) -> None:
    case.store.write("x", "y")
    target = case.dir / "elsewhere"
    shutil.move(case.folder, target)
    case.folder.symlink_to(target)
    case.refused(lambda: case.store.read("x"), "link")
    case.refused(lambda: case.store.write("z", "w"), "link")
    case.refused(case.store.listing, "link")


def test_a_link_in_place_of_a_file_is_not_read(case: Case) -> None:
    case.store.write("x", "y")
    outside = case.dir / "outside.md"
    outside.write_text("secret", encoding="utf-8")
    (case.folder / "x.md").unlink()
    (case.folder / "x.md").symlink_to(outside)
    case.refused(lambda: case.store.read("x"), "link")
    assert case.store.listing() == []


def test_a_temporary_file_that_is_a_link_is_not_followed(case: Case) -> None:
    case.store.write("x", "y")
    outside = case.dir / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    (case.folder / "x.tmp").symlink_to(outside)
    case.refused(lambda: case.store.write("x", "z"), "could not be saved")
    assert outside.read_text(encoding="utf-8") == "keep"


def test_an_unreadable_memory_is_reported_without_details(case: Case) -> None:
    case.store.write("x", "y")
    (case.folder / "x.md").write_bytes(b"\xff\xfe")
    case.refused(lambda: case.store.read("x"), "cannot be read", "UnicodeDecodeError")
