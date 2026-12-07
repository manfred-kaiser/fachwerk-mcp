# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The record of a run: what is kept so that a run can be read again later."""

from __future__ import annotations

import dataclasses
import json
import tarfile
from typing import TYPE_CHECKING

from fachwerk_mcp.measure import agent, report, runner, tasks
from tests.measure import support

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

STREAM_WITH_COST = (
    '{"type":"result","num_turns":3,"duration_ms":2500,"total_cost_usd":0.25,'
    '"usage":{"input_tokens":10,"output_tokens":42,'
    '"cache_read_input_tokens":900,"cache_creation_input_tokens":90},"result":"the answer"}\n'
)


def _options(folder: Path) -> runner.Options:
    return runner.Options(
        project=support.make_project(folder),
        out=folder / "out",
        model="sonnet",
        arms=(agent.ALWAYS,),
        runs=1,
        budget=2.0,
        seconds=60.0,
    )


def test_a_run_is_recorded_with_its_command_stderr_change_state_and_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support.fake_claude(
        tmp_path,
        monkeypatch,
        body="echo changed > marker.txt\necho oops >&2\n",
        stream=STREAM_WITH_COST,
    )
    loaded = tasks.load(support.make_tasks(tmp_path))
    chosen = _options(tmp_path)
    runner.execute(loaded, chosen, lambda _line: None)

    record = chosen.out / "runs" / "write-marker-always-1"
    assert (
        "--mcp-config"
        in json.loads((record / "command.json").read_text("utf-8"))["words"]
    )
    assert "oops" in (record / "stderr.txt").read_text(encoding="utf-8")
    assert "+changed" in (record / "diff.patch").read_text(encoding="utf-8")
    assert (record / "check.txt").is_file()
    assert (record / "mcp.json").is_file()
    with tarfile.open(record / "project.tar.gz") as archive:
        names = archive.getnames()
    assert "project/marker.txt" in names
    assert not any(".venv" in name for name in names)
    environment = json.loads((chosen.out / "environment.json").read_text("utf-8"))
    assert environment["model"] == "sonnet"


def test_the_row_has_the_cost_and_all_kinds_of_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support.fake_claude(tmp_path, monkeypatch, stream=STREAM_WITH_COST)
    loaded = tasks.load(support.make_tasks(tmp_path))
    chosen = _options(tmp_path)
    row = runner.execute(loaded, chosen, lambda _line: None)[0]
    assert row.cost_usd == 0.25
    assert (row.input_tokens, row.cache_read_tokens, row.cache_write_tokens) == (
        10,
        900,
        90,
    )
    assert "$0.250" in (chosen.out / runner.SUMMARY_NAME).read_text(encoding="utf-8")


def test_a_csv_file_of_an_older_version_without_the_cost_is_still_read(
    tmp_path: Path,
) -> None:
    old_columns = [
        "task",
        "arm",
        "run",
        "model",
        "status",
        "solved",
        "turns",
        "seconds",
        "output_tokens",
        "first_context",
        "context_growth",
        "server_calls",
        "native_python_edits",
        "tool_errors",
    ]
    path = tmp_path / "runs.csv"
    path.write_text(
        ",".join(old_columns) + "\nt,own,1,sonnet,ok,True,3,2.5,42,100,50,0,0,0\n",
        encoding="utf-8",
    )
    rows = report.read(path)
    assert len(rows) == 1
    assert rows[0].cost_usd == 0.0
    assert rows[0].cache_read_tokens == 0


STREAM_TWO_REQUESTS = (
    '{"type":"assistant","message":{"usage":{"input_tokens":2,'
    '"cache_read_input_tokens":12000,"cache_creation_input_tokens":6800},"content":[]}}\n'
    '{"type":"assistant","message":{"usage":{"input_tokens":2,'
    '"cache_read_input_tokens":18800,"cache_creation_input_tokens":900},"content":[]}}\n'
    '{"type":"result","num_turns":2,"duration_ms":1000,"total_cost_usd":0.1,'
    '"usage":{"output_tokens":10},"result":"the answer"}\n'
)


def test_the_row_has_what_the_first_request_read_from_the_cache_and_wrote_to_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support.fake_claude(tmp_path, monkeypatch, stream=STREAM_TWO_REQUESTS)
    loaded = tasks.load(support.make_tasks(tmp_path))
    chosen = _options(tmp_path)
    row = runner.execute(loaded, chosen, lambda _line: None)[0]
    assert row.first_cache_read_tokens == 12000
    assert row.first_cache_write_tokens == 6800
    assert "| 12.0k |" in (chosen.out / runner.SUMMARY_NAME).read_text(encoding="utf-8")


def test_a_warm_up_run_per_arm_is_made_but_not_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_log = support.fake_claude(tmp_path, monkeypatch)
    loaded = tasks.load(support.make_tasks(tmp_path))
    chosen = dataclasses.replace(
        _options(tmp_path), arms=(agent.OWN, agent.ALWAYS), warmup=True
    )
    said: list[str] = []
    rows = runner.execute(loaded, chosen, said.append)
    assert len(rows) == 4
    assert sum("warm-up" in line for line in said) == 2
    assert len(claude_log.read_text(encoding="utf-8").splitlines()) == 6
    assert (chosen.out / "raw" / "write-marker-own-0.jsonl").is_file()
    assert len(report.read(chosen.out / runner.CSV_NAME)) == 4
    runner.execute(loaded, chosen, lambda _line: None)
    assert len(claude_log.read_text(encoding="utf-8").splitlines()) == 6
