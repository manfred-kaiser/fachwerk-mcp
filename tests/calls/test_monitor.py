# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The live picture of the tool calls: running calls, the last finished ones, counts; no arguments and no paths."""

from __future__ import annotations

from fachwerk_mcp.calls.monitor import MONITOR, RECENT, Monitor


def test_a_running_call_shows_its_duration_and_leaves_the_list_when_it_ends() -> None:
    monitor = Monitor()
    first = monitor.begin("grep", "proj")
    picture = monitor.snapshot()
    assert [c["tool"] for c in picture["running"]] == ["grep"]
    assert picture["running"][0]["project"] == "proj"
    assert picture["calls"] == 0
    monitor.end(first, "ok", 0.5)
    picture = monitor.snapshot()
    assert picture["running"] == []
    assert picture["calls"] == 1
    assert picture["errors"] == 0
    assert {k: v for k, v in picture["recent"][0].items() if k != "at"} == {
        "tool": "grep",
        "project": "proj",
        "kind": "ok",
        "seconds": 0.5,
    }


def test_errors_are_counted_and_the_newest_call_comes_first() -> None:
    monitor = Monitor()
    monitor.end(monitor.begin("a", "p"), "ok", 0.1)
    monitor.end(monitor.begin("b", "p"), "timeout", 150.0)
    monitor.note("c", "p", "busy")
    picture = monitor.snapshot()
    assert [c["tool"] for c in picture["recent"]] == ["c", "b", "a"]
    assert (picture["calls"], picture["errors"]) == (3, 2)


def test_only_the_last_calls_are_kept_and_an_unknown_end_is_ignored() -> None:
    monitor = Monitor()
    monitor.end(999, "ok", 1.0)
    assert monitor.snapshot()["calls"] == 0
    for number in range(50):
        monitor.note(f"t{number}", "p", "ok")
    picture = monitor.snapshot()
    assert picture["calls"] == 50
    assert len(picture["recent"]) == RECENT
    assert picture["recent"][0]["tool"] == "t49"


def test_the_running_calls_are_listed_oldest_first() -> None:
    monitor = Monitor()
    monitor.begin("first", "p")
    monitor.begin("second", "p")
    assert [c["tool"] for c in monitor.snapshot()["running"]] == ["first", "second"]


def test_the_process_monitor_exists() -> None:
    assert isinstance(MONITOR, Monitor)
