# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The rights that level, profile and project settings give together."""

from __future__ import annotations

import pytest

from fachwerk_mcp.code import profiles


def test_the_level_alone() -> None:
    read = profiles.effective("read")
    write = profiles.effective("write")
    run = profiles.effective("run")
    assert (read.write, read.run, read.memory_write) == (False, False, False)
    assert (write.write, write.run, write.memory_write) == (True, False, True)
    assert (run.write, run.run, run.memory_write) == (True, True, True)
    assert not run.quiet
    assert read.name == "read"
    assert write.name == "edit"
    assert run.name == "edit + commands"
    assert not read.notes


def test_the_unsandboxed_level_allows_what_run_allows() -> None:
    rights = profiles.effective("run-unsandboxed")
    assert (rights.write, rights.run) == (True, True)


def test_an_unknown_level_allows_nothing() -> None:
    rights = profiles.effective("bogus")
    assert (rights.write, rights.run, rights.memory_write) == (False, False, False)
    assert rights.name == "bogus"


def test_a_profile_only_narrows() -> None:
    wide = profiles.effective("read", profile="auto")
    assert (wide.write, wide.run) == (False, False)
    assert not wide.quiet
    assert len(wide.notes) == 2
    narrow = profiles.effective("run", profile="edit")
    assert (narrow.write, narrow.run) == (True, False)
    assert narrow.name == "edit"


def test_the_auto_profile_is_quiet_only_when_it_may_run() -> None:
    allowed = profiles.effective("run", profile="auto")
    assert (allowed.write, allowed.run, allowed.quiet) == (True, True, True)
    assert not profiles.effective("write", profile="auto").quiet


def test_plan_writes_memories_but_no_code() -> None:
    rights = profiles.effective("run", profile="plan")
    assert (rights.write, rights.run, rights.memory_write) == (False, False, True)
    assert not profiles.effective("run", profile="read").memory_write


def test_an_unknown_profile_is_named_and_ignored() -> None:
    rights = profiles.effective("write", profile="wild")
    assert rights.write
    assert "unknown" in rights.notes[0]
    assert "'wild'" in rights.notes[0]


def test_read_only_of_the_project_wins() -> None:
    rights = profiles.effective("run", read_only=True)
    assert (rights.write, rights.run, rights.quiet) == (False, False, False)
    assert "read only" in rights.name
    assert "read only" in rights.notes[0]


def test_read_only_adds_no_note_when_nothing_was_narrowed() -> None:
    rights = profiles.effective("read", read_only=True)
    assert not rights.notes
    assert rights.name == "read (read only)"


def test_excluded_names_lose_the_prefix() -> None:
    rights = profiles.effective(
        "write", exclude=frozenset({"code_move_file", "memory_delete"})
    )
    assert rights.excluded == frozenset({"move_file", "memory_delete"})


def test_names_and_aliases() -> None:
    for name in profiles.PROFILES:
        assert profiles.find(name) is not None
    auto = profiles.find("AUTO")
    assert auto is not None
    assert auto.name == "auto"
    for alias in ("No Questions", "no-questions", " no questions "):
        found = profiles.find(alias)
        assert found is not None
        assert found.name == "auto"
    assert profiles.find("whatever") is None
    assert profiles.find("") is None


@pytest.mark.parametrize("name", sorted(profiles.PROFILES))
def test_a_profile_never_runs_without_writing(name: str) -> None:
    profile = profiles.PROFILES[name]
    assert profile.write or not profile.run
