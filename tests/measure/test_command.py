# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`fachwerk-mcp measure` on the command line."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp import cli
from tests.measure import support

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _xdg_folders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("CONFIG", "STATE", "CACHE"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))


def arguments(folder: Path, *extra: str) -> list[str]:
    return [
        "measure",
        str(support.make_tasks(folder)),
        "--project",
        str(support.make_project(folder)),
        "--out",
        str(folder / "out"),
        *extra,
    ]


def test_a_dry_run_says_what_it_would_do_and_starts_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    record = support.fake_claude(tmp_path, monkeypatch)
    assert cli.main(arguments(tmp_path, "--dry-run", "--runs", "3")) == 0
    out = capsys.readouterr().out
    assert "12 runs: 2 tasks, arms own, always, 3 per task and arm, model sonnet" in out
    assert not record.exists()
    assert not (tmp_path / "out").exists()


def test_a_dry_run_does_not_need_claude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert cli.main(arguments(tmp_path, "--dry-run")) == 0


def test_without_a_terminal_it_starts_only_with_yes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    record = support.fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: False)
    assert cli.main(arguments(tmp_path)) == 2
    assert "pass --yes" in capsys.readouterr().err
    assert not record.exists()


def test_with_yes_the_runs_are_made_and_the_summary_is_printed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    support.fake_claude(tmp_path, monkeypatch)
    assert cli.main(arguments(tmp_path, "--yes", "--runs", "1")) == 0
    out = capsys.readouterr().out
    assert "[4/4] answer, always, run 1: solved" in out
    assert "### write-marker" in out
    assert (tmp_path / "out" / "runs.csv").is_file()
    assert (tmp_path / "out" / "summary.md").is_file()


def test_a_run_that_is_not_solved_gives_exit_status_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support.fake_claude(tmp_path, monkeypatch, body="")
    assert cli.main(arguments(tmp_path, "--yes", "--runs", "1", "--arms", "own")) == 1


@pytest.mark.parametrize(("answer", "status"), [("y", 0), ("n", 2), ("", 2)])
def test_on_a_terminal_it_asks_first(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: str,
    status: int,
) -> None:
    record = support.fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    questions: list[str] = []

    def reply(question: str) -> str:
        questions.append(question)
        return answer

    monkeypatch.setattr("builtins.input", reply)
    assert cli.main(arguments(tmp_path, "--runs", "1", "--arms", "own")) == status
    assert questions == ["Start 2 runs? Each may spend up to $2. [y/N] "]
    assert record.exists() == (status == 0)
    assert ("nothing started" in capsys.readouterr().out) == (status == 2)


def test_an_unknown_arm_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    support.fake_claude(tmp_path, monkeypatch)
    assert cli.main(arguments(tmp_path, "--yes", "--arms", "own,fast")) == 2
    assert "unknown arm 'fast'" in capsys.readouterr().err


def test_a_server_that_cannot_be_started_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    support.fake_claude(tmp_path, monkeypatch)
    assert cli.main(arguments(tmp_path, "--yes", "--server", "/no/such/server")) == 2
    assert "--server: /no/such/server is not a program" in capsys.readouterr().err


def test_a_named_server_is_used_by_the_arms_with_the_server_and_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support.fake_claude(tmp_path, monkeypatch)
    server = support.fake_server(tmp_path, "9.9.9")
    extra = ("--yes", "--runs", "1", "--server", str(server))
    assert cli.main(arguments(tmp_path, *extra)) == 0
    out = tmp_path / "out"
    environment = json.loads((out / "environment.json").read_text(encoding="utf-8"))
    assert environment["server_command"] == str(server)
    assert environment["server_version"] == "fachwerk-mcp 9.9.9"
    entry = json.loads(
        (out / "runs" / "write-marker-always-1" / "mcp.json").read_text(
            encoding="utf-8"
        )
    )
    assert entry["mcpServers"]["fachwerk"]["command"] == str(server)
    assert not (out / "runs" / "write-marker-own-1" / "mcp.json").exists()


def test_a_missing_claude_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert cli.main(arguments(tmp_path, "--yes")) == 2
    assert "not on the PATH" in capsys.readouterr().err


def test_a_broken_tasks_file_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "broken.toml"
    broken.write_text("nothing here\n[[x", encoding="utf-8")
    assert cli.main(["measure", str(broken), "--yes"]) == 2
    assert "not valid TOML" in capsys.readouterr().err
