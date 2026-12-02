# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The evaluation of the call log: slow calls, repeated reads, the digest of the arguments."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.calls import log

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _no_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(log.ENV, raising=False)


def row(
    tool: str, seconds: float = 0.1, key: str = "", root: str = "r1"
) -> dict[str, object]:
    return {
        "t": "2026-12-01T10:00:00+0100",
        "tool": tool,
        "root": root,
        "kind": "ok",
        "ok": True,
        "sec": seconds,
        "wait": 0.0,
        "key": key,
    }


def test_equal_arguments_give_the_same_digest_whatever_the_order() -> None:
    first = log.args_digest({"path": "a.py", "start": 1})
    assert first == log.args_digest({"start": 1, "path": "a.py"})
    assert first != log.args_digest({"path": "b.py", "start": 1})
    assert len(first) == 8


def test_the_digest_does_not_contain_the_arguments() -> None:
    assert "secret-path" not in log.args_digest({"path": "secret-path"})


def test_the_line_of_a_call_carries_the_digest_but_no_arguments(tmp_path: Path) -> None:
    log.record(
        "code_read_file",
        log.Outcome(
            kind="ok", seconds=0.1, args_key=log.args_digest({"path": "secret-path"})
        ),
        state_dir=tmp_path,
        root=tmp_path,
    )
    raw = (tmp_path / log.FILE_NAME).read_text(encoding="utf-8")
    assert "secret-path" not in raw
    assert json.loads(raw)["key"] == log.args_digest({"path": "secret-path"})


def test_a_call_without_a_digest_has_no_key_field(tmp_path: Path) -> None:
    log.record(
        "code_grep",
        log.Outcome(kind="ok", seconds=0.1),
        state_dir=tmp_path,
        root=tmp_path,
    )
    assert "key" not in json.loads(
        (tmp_path / log.FILE_NAME).read_text(encoding="utf-8")
    )


def test_slow_calls_are_listed_slowest_first() -> None:
    text = log.slow_calls(
        [row("code_grep", 0.2), row("code_run_tests", 9.0), row("code_check", 6.5)]
    )
    lines = text.splitlines()
    assert lines[0].startswith("Slow calls (at least 5 s")
    assert "code_run_tests" in lines[1]
    assert "code_check" in lines[2]
    assert "code_grep" not in text


def test_no_slow_call_gives_an_empty_text() -> None:
    assert not log.slow_calls([row("code_grep", 0.2)])
    assert not log.slow_calls([row("code_grep", 3.0)], seconds=4)
    assert log.slow_calls([row("code_grep", 3.0)], seconds=2)


def test_the_same_read_three_times_is_a_repeat() -> None:
    rows = [row("code_read_file", key="aaaa1111")] * 3 + [
        row("code_read_file", key="bbbb2222")
    ] * 2
    text = log.repeated_calls(rows)
    assert "3x" in text
    assert "aaaa1111" in text
    assert "bbbb2222" not in text


def test_repeats_are_counted_per_project_and_only_for_reads() -> None:
    rows = [row("code_read_file", key="k", root=f"r{i}") for i in range(3)]
    rows += [row("code_run_tests", key="t")] * 5
    rows += [row("code_read_file", key="")] * 4
    assert not log.repeated_calls(rows)


def test_the_report_joins_the_parts_and_leaves_out_empty_ones() -> None:
    quiet = log.report([row("code_grep", 0.1, key="a")])
    assert "Slow calls" not in quiet
    assert "Repeated reads" not in quiet
    loud = log.report([row("code_read_file", 6.0, key="a")] * 3, slow_seconds=5)
    assert "Slow calls" in loud
    assert "Repeated reads" in loud
    assert log.report([]) == "No calls in the log."


@pytest.mark.parametrize(
    "message",
    [
        "Refused: .env looks like a secret file",
        "the file holds credentials",
        "secret in the text",
    ],
)
def test_a_refusal_because_of_a_secret_has_its_own_reason(message: str) -> None:
    assert log.classify(message) == "secret"
