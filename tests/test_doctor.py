# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`fachwerk-mcp doctor` and `fachwerk-mcp init`: the report names each problem with its fix, and a working project gets no FAIL."""

from __future__ import annotations

import shutil
import sys
import venv
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp import cli, doctor
from fachwerk_mcp.cli import main
from fachwerk_mcp.code import ty_setup

if TYPE_CHECKING:
    from fachwerk_mcp.storage.dirs import Dirs

TY = shutil.which("ty", path=str(Path(sys.executable).parent))
pytestmark = pytest.mark.skipif(
    TY is None, reason="ty is not installed next to the interpreter"
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    return folder


@pytest.fixture
def hide_ty(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Make the ty of the test environment invisible (nothing on PATH, none next to the server)."""
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setattr(ty_setup, "server_python", lambda: "")


def statuses(checks: list[doctor.Check]) -> list[str]:
    return [check.status for check in checks]


def test_a_project_with_an_environment_has_no_failure(
    project: Path, dirs: Dirs, monkeypatch: pytest.MonkeyPatch
) -> None:
    venv.create(project / ".venv", with_pip=False)
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    checks = doctor.project_checks(project, dirs, start=False)
    assert doctor.FAIL not in statuses(checks)
    text = doctor.render(project, checks)
    assert "ruff " in text
    assert "environment: " in text
    assert "ty resolves every package the project imports" in text
    assert doctor.exit_code(checks) == 0


def test_a_project_without_an_environment_fails_with_the_command(
    project: Path, dirs: Dirs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("FACHWERK_MCP_PYTHON", raising=False)
    (project / "requirements.txt").write_text("requests\n", encoding="utf-8")
    checks = doctor.project_checks(project, dirs, start=False)
    failed = [check for check in checks if check.status == doctor.FAIL]
    assert len(failed) == 1
    assert "no environment of the project was found" in failed[0].text
    assert "-m pip install -r requirements.txt" in failed[0].text
    assert doctor.exit_code(checks) == 1
    assert "keep the server from working" in doctor.render(project, checks)


@pytest.mark.usefixtures("hide_ty")
def test_a_missing_ty_program_names_the_reinstall(project: Path, dirs: Dirs) -> None:
    venv.create(project / ".venv", with_pip=False)
    checks = doctor.project_checks(project, dirs, start=False)
    failed = [check.text for check in checks if check.status == doctor.FAIL]
    assert any("--force-reinstall fachwerk-mcp" in text for text in failed)


def test_a_rule_that_is_switched_off_fails_with_its_fix(
    project: Path, dirs: Dirs
) -> None:
    venv.create(project / ".venv", with_pip=False)
    (project / "ty.toml").write_text(
        '[rules]\nmissing-argument = "ignore"\n', encoding="utf-8"
    )
    checks = doctor.project_checks(project, dirs, start=False)
    failed = [check.text for check in checks if check.status == doctor.FAIL]
    assert any("remove the `ignore`" in text for text in failed)


def test_an_uninstalled_package_is_a_warning_naming_it(
    project: Path, dirs: Dirs
) -> None:
    venv.create(project / ".venv", with_pip=False)
    (project / "app.py").write_text("import notinstalledpkg\n", encoding="utf-8")
    checks = doctor.project_checks(project, dirs, start=False)
    warned = [check.text for check in checks if check.status == doctor.WARN]
    assert any("notinstalledpkg" in text for text in warned)
    assert doctor.exit_code(checks) == 0


def test_the_server_is_started_the_way_a_client_does(project: Path) -> None:
    venv.create(project / ".venv", with_pip=False)
    check = doctor.start_check(project)
    assert check.status == doctor.OK, check.text
    assert "offers 19 tools" in check.text


def test_the_command_line_prints_the_report_and_the_exit_status(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    venv.create(project / ".venv", with_pip=False)
    status = main(["doctor", "--project", str(project), "--no-start"])
    out = capsys.readouterr().out
    assert status == 0
    assert out.startswith(f"fachwerk-mcp doctor for {project}")


def test_init_names_the_clients_it_connected(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = main(["init", "cursor", "vscode", "--project", str(project)])
    out = capsys.readouterr().out
    assert status == 0
    assert "cursor: configured" in out
    assert "vscode: configured" in out
    assert (project / ".cursor" / "mcp.json").is_file()
    assert main(["init", "cursor", "--project", str(project)]) == 0
    assert "cursor: already configured" in capsys.readouterr().out


def test_init_without_a_client_on_the_machine_says_what_to_name(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert main(["init", "--project", str(project)]) == 1
    assert "name one: fachwerk-mcp init" in capsys.readouterr().err


@pytest.fixture
def two_clients(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Put a `codex` and a `cursor` on the PATH (programs that do nothing) and point `CODEX_HOME` at an empty folder; return that folder and the project."""
    folder = tmp_path / "bin"
    folder.mkdir()
    for name in ("codex", "cursor"):
        (folder / name).write_text("#!/bin/sh\n", encoding="utf-8")
        (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    project = tmp_path / "work"
    project.mkdir()
    return home, project


def test_init_without_a_client_name_and_without_a_terminal_writes_nothing(
    two_clients: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, project = two_clients
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: False)
    assert main(["init", "--project", str(project)]) == 1
    err = capsys.readouterr().err
    assert "clients found: codex, cursor" in err
    assert "--all" in err
    assert not list(home.iterdir())
    assert not (project / ".cursor").exists()


def test_init_asks_for_each_client_and_connects_only_the_ones_confirmed(
    two_clients: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, project = two_clients
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    questions: list[str] = []
    answers = iter(["n", "y"])

    def answer(question: str) -> str:
        questions.append(question)
        return next(answers)

    monkeypatch.setattr("builtins.input", answer)
    assert main(["init", "--project", str(project)]) == 0
    assert "Connect codex? It appends a table" in questions[0]
    assert "Connect cursor?" in questions[1]
    assert not list(home.iterdir())
    assert (project / ".cursor" / "mcp.json").is_file()
    assert "cursor: configured" in capsys.readouterr().out


def test_init_with_no_answer_connects_nothing(
    two_clients: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, project = two_clients
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _question: "")
    assert main(["init", "--project", str(project)]) == 0
    assert "Nothing connected." in capsys.readouterr().out
    assert not list(home.iterdir())
    assert not (project / ".cursor").exists()


def test_init_all_connects_every_client_found_without_asking(
    two_clients: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    home, project = two_clients
    assert main(["init", "--all", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "codex: configured" in out
    assert "cursor: configured" in out
    assert (home / "config.toml").is_file()


def test_init_with_an_unknown_client_is_an_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", "emacs", "--project", str(project)]) == 2
    assert "unknown client 'emacs'" in capsys.readouterr().err


def test_a_settings_file_that_names_a_removed_tool_is_warned_about(
    project: Path, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text(
        '{"permissions": {"allow": ["mcp__fachwerk__code_read_symbol", "mcp__fachwerk__code_read"]}}',
        encoding="utf-8",
    )
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text(
        '{"allow": ["mcp__fachwerk__server_info"]}', encoding="utf-8"
    )
    check = doctor.removed_tools_check(project, home)
    assert check is not None
    assert check.status == doctor.WARN
    assert "code_read_symbol" in check.text
    assert "mcp__fachwerk__server_info" in check.text
    assert "fachwerk-mcp init" in check.text
    assert str(project / ".claude" / "settings.json") in check.text


def test_the_new_tool_names_and_missing_files_give_no_warning(
    project: Path, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    assert doctor.removed_tools_check(project, home) is None
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text(
        '{"allow": ["mcp__fachwerk__code_read", "mcp__fachwerk__fachwerk", "mcp__fachwerk__config"]}',
        encoding="utf-8",
    )
    assert doctor.removed_tools_check(project, home) is None
