# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The runs of a measurement, with a `claude` that only pretends."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.measure import agent, report, runner, tasks
from tests.measure import support

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def options(
    folder: Path, *, arms: tuple[str, ...] = (agent.OWN,), runs: int = 1
) -> runner.Options:
    return runner.Options(
        project=support.make_project(folder),
        out=folder / "out",
        model="sonnet",
        arms=arms,
        runs=runs,
        budget=2.0,
        seconds=60.0,
    )


def test_the_planned_runs_alternate_so_an_interrupted_measurement_stays_balanced(
    tmp_path: Path,
) -> None:
    loaded = tasks.load(support.make_tasks(tmp_path))
    planned = runner.plan(
        loaded, options(tmp_path, arms=(agent.OWN, agent.ALWAYS), runs=2)
    )
    assert [(number, task.name, arm) for number, task, arm in planned][:4] == [
        (1, "write-marker", "own"),
        (1, "write-marker", "always"),
        (1, "answer", "own"),
        (1, "answer", "always"),
    ]
    assert len(planned) == 8


def test_runs_are_made_in_copies_checked_and_written_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = support.fake_claude(tmp_path, monkeypatch)
    loaded = tasks.load(support.make_tasks(tmp_path))
    chosen = options(tmp_path, arms=(agent.OWN, agent.ALWAYS))
    said: list[str] = []
    rows = runner.execute(loaded, chosen, said.append)
    assert len(rows) == 4
    assert all(row.solved for row in rows)
    first = rows[0]
    assert (first.turns, first.seconds, first.output_tokens) == (3, 2.5, 42)
    assert first.first_context == 1000
    assert {row.arm: row.server_calls for row in rows[:2]} == {"own": 1, "always": 1}
    assert not (chosen.project / "marker.txt").exists()
    assert (chosen.out / "raw" / "write-marker-own-1.jsonl").is_file()
    assert "| own | 1 | 1 |" in (chosen.out / runner.SUMMARY_NAME).read_text(
        encoding="utf-8"
    )
    assert len(said) == 4
    assert "[1/4] write-marker, own, run 1: solved" in said[0]
    log = record.read_text(encoding="utf-8")
    assert str(chosen.project) not in log
    assert log.count("--mcp-config") == 2


def test_a_second_call_does_not_repeat_runs_that_are_in_the_csv_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = support.fake_claude(tmp_path, monkeypatch)
    loaded = tasks.load(support.make_tasks(tmp_path))
    chosen = options(tmp_path)
    runner.execute(loaded, chosen, lambda _line: None)
    said: list[str] = []
    rows = runner.execute(loaded, chosen, said.append)
    assert len(rows) == 2
    assert all("skipped" in line for line in said)
    assert record.read_text(encoding="utf-8").count("\n") == 2
    assert len(report.read(chosen.out / runner.CSV_NAME)) == 2


def test_a_result_that_fails_its_check_is_not_solved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support.fake_claude(tmp_path, monkeypatch, body="")
    loaded = tasks.load(support.make_tasks(tmp_path))
    rows = runner.execute(loaded, options(tmp_path), lambda _line: None)
    assert {row.task: row.solved for row in rows} == {
        "write-marker": False,
        "answer": True,
    }


def test_a_run_without_the_final_result_is_not_solved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support.fake_claude(tmp_path, monkeypatch, stream="")
    loaded = tasks.load(support.make_tasks(tmp_path))
    rows = runner.execute(loaded, options(tmp_path), lambda _line: None)
    assert not any(row.solved for row in rows)


def test_a_failed_agent_is_not_solved_and_names_the_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support.fake_claude(tmp_path, monkeypatch, body="touch marker.txt\nexit 4\n")
    loaded = tasks.load(support.make_tasks(tmp_path))
    rows = runner.execute(loaded, options(tmp_path), lambda _line: None)
    assert [row.status for row in rows] == ["exit 4", "exit 4"]
    assert not any(row.solved for row in rows)


def test_a_task_without_a_check_is_warned_about(tmp_path: Path) -> None:
    loaded = tasks.load(
        support.make_tasks(tmp_path, '[[task]]\nname = "a"\nprompt = "x"\n')
    )
    warnings = runner.preflight(loaded, support.make_project(tmp_path))
    assert warnings == ["task `a` has no check: every result counts as solved"]


def test_a_check_that_passes_before_the_agent_acts_is_warned_about(
    tmp_path: Path,
) -> None:
    loaded = tasks.load(
        support.make_tasks(
            tmp_path, '[[task]]\nname = "a"\nprompt = "x"\ncheck = "test -f app.py"\n'
        )
    )
    warnings = runner.preflight(loaded, support.make_project(tmp_path))
    assert warnings == ["the check of task `a` passes before the agent did anything"]


def test_a_setup_command_prepares_the_copy_for_the_check(tmp_path: Path) -> None:
    loaded = tasks.load(
        support.make_tasks(
            tmp_path,
            '[[task]]\nname = "a"\nprompt = "x"\nsetup = "touch seeded"\ncheck = "test -f seeded"\n',
        )
    )
    project = support.make_project(tmp_path)
    assert runner.preflight(loaded, project) == [
        "the check of task `a` passes before the agent did anything"
    ]
    assert not (project / "seeded").exists()
