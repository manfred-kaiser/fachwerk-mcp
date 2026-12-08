# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`fachwerk-mcp doctor` and `fachwerk-mcp init`: the report names each problem with its fix, and a working project gets no FAIL."""

from __future__ import annotations

import json
import os
import shutil
import sys
import venv
from pathlib import Path

import pytest

from fachwerk_mcp import cli, doctor
from fachwerk_mcp.cli import main
from fachwerk_mcp.clients import install, wrapup
from fachwerk_mcp.code import ty_setup
from fachwerk_mcp.code.env import project_environment
from fachwerk_mcp.storage.dirs import Dirs
from tests.conftest import real_runnable
from tests.envs import fake_python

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
    assert "ty finds every package the project imports" in text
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
    assert "no Python environment found" in failed[0].text
    assert any("-m pip install -r requirements.txt" in step for step in failed[0].fix)
    assert doctor.exit_code(checks) == 1
    report = doctor.render(project, checks)
    assert "1 problem keeps the server from working" in report
    assert "Fix: python3 -m venv .venv" in report


@pytest.mark.usefixtures("hide_ty")
def test_a_missing_ty_program_names_the_reinstall(project: Path, dirs: Dirs) -> None:
    venv.create(project / ".venv", with_pip=False)
    checks = doctor.project_checks(project, dirs, start=False)
    failed = [check for check in checks if check.status == doctor.FAIL]
    assert any(
        "--force-reinstall fachwerk-mcp" in step
        for check in failed
        for step in check.fix
    )


def test_a_rule_that_is_switched_off_fails_with_its_fix(
    project: Path, dirs: Dirs
) -> None:
    venv.create(project / ".venv", with_pip=False)
    (project / "ty.toml").write_text(
        '[rules]\nmissing-argument = "ignore"\n', encoding="utf-8"
    )
    checks = doctor.project_checks(project, dirs, start=False)
    failed = [check for check in checks if check.status == doctor.FAIL]
    assert any("missing argument (rule missing-argument)" in c.text for c in failed)
    assert any("remove those `ignore`" in step for c in failed for step in c.fix)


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
    assert main(["init", "--project", str(project)]) == 2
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
    (project / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    return home, project


def test_init_without_a_client_name_and_without_a_terminal_writes_nothing(
    two_clients: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, project = two_clients
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: False)
    assert main(["init", "--project", str(project)]) == 2
    err = capsys.readouterr().err
    assert "clients found: codex (program codex), cursor (program cursor)" in err
    assert "--all" in err
    assert not list(home.iterdir())
    assert not (project / ".cursor").exists()


def test_init_without_standard_input_does_not_crash(
    two_clients: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, project = two_clients
    monkeypatch.setattr("sys.stdin", None)
    arguments = ["init", "--project", str(project), "--dry-run", "--json"]
    assert main(arguments) == 2
    assert "error" in json.loads(capsys.readouterr().out)
    assert main([*arguments, "--all"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True


def test_init_asks_for_each_client_and_connects_only_the_ones_confirmed(
    two_clients: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, project = two_clients
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(wrapup, "environment_found", lambda *_args: True)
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
    monkeypatch.setattr(wrapup, "environment_found", lambda *_args: True)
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


def test_a_broken_environment_folder_is_named_as_broken(
    project: Path, dirs: Dirs
) -> None:
    python = project / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.symlink_to(project / "gone")
    (project / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
    checks = doctor.project_checks(project, dirs, start=False)
    failed = [check for check in checks if check.status == doctor.FAIL]
    assert len(failed) == 1
    assert ".venv holds no Python interpreter that can be run" in failed[0].text
    assert "venv --clear" in " ".join(failed[0].fix)


def test_an_interpreter_that_cannot_be_run_is_no_environment(
    project: Path, dirs: Dirs
) -> None:
    python = project / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    python.chmod(0o644)
    (project / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
    checks = doctor.project_checks(project, dirs, start=False)
    assert any(
        check.status == doctor.FAIL and "holds no Python interpreter" in check.text
        for check in checks
    )


def test_a_folder_that_is_no_python_project_fails_at_once(
    tmp_path: Path, dirs: Dirs
) -> None:
    empty = tmp_path / "nothing"
    empty.mkdir()
    checks = doctor.project_checks(empty, dirs, start=False)
    failed = [check for check in checks if check.status == doctor.FAIL]
    assert len(failed) == 1
    assert "does not look like a Python project" in failed[0].text
    assert "--project <folder>" in failed[0].fix[0]
    assert not any("environment" in check.text for check in checks)


def test_the_old_name_of_a_rule_that_is_switched_off_is_found_too(
    project: Path, dirs: Dirs
) -> None:
    venv.create(project / ".venv", with_pip=False)
    (project / "ty.toml").write_text(
        '[rules]\nunresolved-import = "ignore"\n', encoding="utf-8"
    )
    checks = doctor.project_checks(project, dirs, start=False)
    assert any(
        check.status == doctor.FAIL and "import that cannot be resolved" in check.text
        for check in checks
    )


def test_the_report_shows_a_finding_with_its_fix_below_it(
    project: Path, dirs: Dirs
) -> None:
    (project / "requirements.txt").write_text("requests\n", encoding="utf-8")
    report = doctor.render(project, doctor.project_checks(project, dirs, start=False))
    lines = report.splitlines()
    head = next(i for i, line in enumerate(lines) if line.startswith("[FAIL]"))
    assert lines[head + 1].startswith("       meant: ")
    assert any(line.startswith("       Fix: python3 -m venv") for line in lines)
    assert max(len(line) for line in lines if line.startswith("[FAIL]")) < 100


def test_a_connected_client_is_named_and_no_client_gives_a_warning(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "cursor").write_text("#!/bin/sh\n", encoding="utf-8")
    (folder / "cursor").chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    unconnected = doctor.client_checks(project)
    assert [check.status for check in unconnected] == [doctor.WARN]
    assert "no client is connected" in unconnected[0].text
    assert unconnected[0].fix == ("fachwerk-mcp init",)
    assert main(["init", "cursor", "--project", str(project), "--no-check"]) == 0
    connected = doctor.client_checks(project)
    assert [check.status for check in connected] == [doctor.OK]
    assert "entry found for this project: cursor" in connected[0].text


def test_a_client_entry_that_differs_is_a_warning_with_the_force_command(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "cursor").write_text("#!/bin/sh\n", encoding="utf-8")
    (folder / "cursor").chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    entry = project / ".cursor" / "mcp.json"
    entry.parent.mkdir()
    entry.write_text(
        '{"mcpServers": {"fachwerk": {"command": "old", "args": []}}}',
        encoding="utf-8",
    )
    checks = doctor.client_checks(project)
    assert checks[0].status == doctor.WARN
    assert "is not the one init writes now" in checks[0].text
    assert checks[0].fix == ("fachwerk-mcp init cursor --force",)


def test_a_client_is_found_by_the_folder_it_left_in_the_home_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert install.detected() == []
    (Path.home() / ".cursor").mkdir()
    assert install.detected() == ["cursor"]
    assert install.how_found("cursor") == "folder ~/.cursor"


def test_init_refuses_a_folder_that_does_not_exist(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", "cursor", "--project", str(tmp_path / "nope")]) == 2
    assert "is not a folder" in capsys.readouterr().err


def test_init_refuses_a_folder_that_is_no_python_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "docs-only"
    folder.mkdir()
    (folder / "README.txt").write_text("hello\n", encoding="utf-8")
    assert main(["init", "cursor", "--project", str(folder)]) == 2
    assert "does not look like a Python project" in capsys.readouterr().err
    assert not (folder / ".cursor").exists()


def test_a_dry_run_says_what_would_be_done_and_that_nothing_changed(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", "cursor", "--project", str(project), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "cursor: would configure: .cursor/mcp.json" in out
    assert "Nothing was changed (dry run)." in out
    assert "configured:" not in out.replace("would configure:", "")
    assert not (project / ".cursor").exists()


def test_init_python_remembers_an_environment_folder_outside_the_project(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name, sub in (("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state")):
        monkeypatch.setenv(name, str(tmp_path / "xdg" / sub))
    elsewhere = tmp_path / "elsewhere"
    venv.create(elsewhere, with_pip=False)
    status = main(
        ["init", "--python", str(elsewhere), "--project", str(project), "--no-check"]
    )
    assert status == 0
    out = capsys.readouterr().out
    assert str(elsewhere / "bin" / "python") in out
    found = project_environment(
        project,
        {},
        global_file=Dirs.from_environment(dict(os.environ)).config_file,
        project_file=Dirs.from_environment(dict(os.environ)).project_config(project),
    )
    assert (found.python, found.kind) == (str(elsewhere / "bin" / "python"), "setting")
    assert not list(project.glob("*.toml"))


def test_init_python_refuses_what_is_no_interpreter(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    assert main(["init", "--python", str(folder), "--project", str(project)]) == 2
    assert "folder without a Python program" in capsys.readouterr().err


def test_init_ends_with_what_is_still_to_do_or_with_ready(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", "cursor", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "Still to do:" in out
    assert "python3 -m venv .venv" in out
    assert "Then run `fachwerk-mcp doctor` to check again." in out
    venv.create(project / ".venv", with_pip=False)
    assert main(["init", "cursor", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "Still to do:" not in out
    assert "Ready." in out
    assert "Reload Window" in out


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


def test_a_folder_inside_a_project_is_named_with_the_folder_to_use(
    project: Path,
) -> None:
    (project / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    inner = project / "src" / "pkg"
    inner.mkdir(parents=True)
    (inner / "mod.py").write_text("X = 1\n", encoding="utf-8")
    problem = doctor.folder_problem(inner)
    assert f"is part of the project in {project}" in problem
    assert doctor.folder_problem(project) == ""
    assert doctor.folder_problem(inner, need_project=False) == ""


def test_the_home_folder_and_a_folder_without_python_are_no_project(
    tmp_path: Path,
) -> None:
    assert "is your home folder" in doctor.folder_problem(Path.home().resolve())
    empty = tmp_path / "empty-project"
    empty.mkdir()
    assert "does not look like a Python project" in doctor.folder_problem(empty)
    assert "is not a folder" in doctor.folder_problem(tmp_path / "gone")


def test_doctor_json_gives_every_check_as_data(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["doctor", "--no-start", "--json", "--project", str(project)])
    data = json.loads(capsys.readouterr().out)
    assert code == (1 if data["failed"] else 0)
    assert data["project"] == str(project)
    assert {"status", "text", "fix"} <= set(data["checks"][0])
    assert data["failed"] == sum(c["status"] == doctor.FAIL for c in data["checks"])


def test_init_json_says_what_was_done_and_what_is_left_without_asking(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["init", "cursor", "--json", "--project", str(project)])
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["clients"][0]["client"] == "cursor"
    assert data["clients"][0]["status"] == install.STATUS_DONE
    assert any(item["fix"] for item in data["still_to_do"])
    assert (project / ".cursor" / "mcp.json").is_file()


def test_init_all_together_with_a_client_name_is_an_error(
    two_clients: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _home, project = two_clients
    assert main(["init", "--all", "cursor", "--project", str(project)]) == 2
    assert "not both" in capsys.readouterr().err
    assert not (project / ".cursor").exists()


def test_a_client_that_is_connected_already_is_not_asked_about(
    two_clients: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _home, project = two_clients
    assert main(["init", "cursor", "--project", str(project), "--no-check"]) == 0
    capsys.readouterr()
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(wrapup, "environment_found", lambda *_args: True)
    questions: list[str] = []

    def answer(question: str) -> str:
        questions.append(question)
        return "n"

    monkeypatch.setattr("builtins.input", answer)
    assert main(["init", "--project", str(project)]) == 0
    assert len(questions) == 1
    assert "Connect codex?" in questions[0]
    assert "cursor: already configured" in capsys.readouterr().out


def test_init_on_a_terminal_without_an_environment_lets_the_user_type_a_path(
    project: Path,
    dirs: Dirs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg" / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg" / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg" / "cache"))
    venv.create(tmp_path / "elsewhere", with_pip=False)
    answers = iter(["1", str(tmp_path / "elsewhere")])
    monkeypatch.setattr("builtins.input", lambda _question: next(answers))
    assert main(["init", "cursor", "--project", str(project), "--no-check"]) == 0
    assert "Python of this project:" in capsys.readouterr().out
    found = project_environment(
        project,
        {},
        global_file=dirs.config_file,
        project_file=dirs.project_config(project),
    )
    assert found.kind == "setting"


def test_init_json_says_whether_the_checks_ran_and_whether_all_is_ready(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["init", "cursor", "--json", "--no-check", "--project", str(project)])
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["checked"] is False
    assert data["ready"] is False
    assert data["reload"] == [wrapup.RELOAD["cursor"]]
    venv.create(project / ".venv", with_pip=False)
    main(["init", "cursor", "--json", "--project", str(project)])
    data = json.loads(capsys.readouterr().out)
    assert data["checked"] is True
    assert data["ready"] is True


def test_init_without_check_does_not_say_ready(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", "cursor", "--no-check", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "Ready." not in out
    assert "not checked" in out


def test_an_error_of_init_is_also_json_on_the_standard_output_with_json(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", "emacs", "--json", "--project", str(project)]) == 2
    captured = capsys.readouterr()
    assert "unknown client 'emacs'" in json.loads(captured.out)["error"]
    assert "unknown client 'emacs'" in captured.err


def test_a_config_folder_named_env_is_not_called_a_broken_environment(
    project: Path, dirs: Dirs
) -> None:
    (project / "env").mkdir()
    (project / "env" / "prod.env").write_text("A=1\n", encoding="utf-8")
    failed = [
        check
        for check in doctor.project_checks(project, dirs, start=False)
        if check.status == doctor.FAIL
    ]
    assert len(failed) == 1
    assert "no Python environment found" in failed[0].text


def test_several_broken_environments_are_named_for_one_command(
    project: Path, dirs: Dirs
) -> None:
    for name in (".venv", "venv"):
        (project / name / "bin").mkdir(parents=True)
        (project / name / "pyvenv.cfg").write_text("", encoding="utf-8")
    failed = [
        check
        for check in doctor.project_checks(project, dirs, start=False)
        if check.status == doctor.FAIL
    ]
    assert "rm -rf .venv venv" in " ".join(failed[0].fix)


def test_a_client_that_cannot_be_checked_is_no_warning_that_never_goes_away(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    (tmp_path / "_home" / ".config" / "zed").mkdir(parents=True)
    checks = doctor.client_checks(project)
    assert [check.status for check in checks] == [doctor.NOTE]
    assert "by hand" in checks[0].text


def test_init_with_every_client_connected_still_ends_with_the_checks(
    two_clients: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _home, project = two_clients
    assert main(["init", "--all", "--project", str(project), "--no-check"]) == 0
    capsys.readouterr()
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(wrapup, "environment_found", lambda *_args: True)
    monkeypatch.setattr("builtins.input", lambda _question: "n")
    assert main(["init", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "already configured" in out
    assert "Nothing connected" not in out
    assert "So that the client loads the server" in out


def test_init_python_alone_sets_the_python_and_exits_zero(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["init", "--python", sys.executable, "--project", str(project)])
    captured = capsys.readouterr()
    assert code == 0
    assert "Python of this project:" in captured.out
    assert "No client was connected" not in captured.err


def test_init_codex_does_not_need_a_project_folder(
    two_clients: tuple[Path, Path], tmp_path: Path
) -> None:
    home, _project = two_clients
    empty = tmp_path / "nothing"
    empty.mkdir()
    assert main(["init", "codex", "--project", str(empty), "--no-check"]) == 0
    assert (home / "config.toml").is_file()


def test_choosing_none_still_shows_how_to_create_the_environment(
    two_clients: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _home, project = two_clients
    (project / "requirements.txt").write_text("requests\n", encoding="utf-8")
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _question: "")
    assert main(["init", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "Nothing connected." in out
    assert "Still to do:" in out
    assert "python3 -m venv .venv" in out


def test_a_hatch_project_without_hatch_is_told_to_install_it_first(
    project: Path,
    dirs: Dirs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    (project / "pyproject.toml").write_text(
        '[project]\nname = "x"\n\n[tool.hatch.envs.default]\ndependencies = ["pytest"]\n',
        encoding="utf-8",
    )
    failed = [
        check
        for check in doctor.project_checks(project, dirs, start=False)
        if check.status == doctor.FAIL
    ]
    assert "hatch is not installed" in failed[0].fix[0]


def test_doctor_runs_hatch_only_when_asked(
    project: Path, dirs: Dirs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FACHWERK_MCP_PYTHON", raising=False)
    (project / "pyproject.toml").write_text(
        '[project]\nname = "x"\n\n[tool.hatch.envs.default]\ndependencies = ["pytest"]\n'
        "[tool.hatch.envs.test]\ndependencies = []\n",
        encoding="utf-8",
    )
    env = tmp_path / "envs" / "default"
    python = fake_python(env)
    log = tmp_path / "hatch.log"
    tools = tmp_path / "tools"
    tools.mkdir()
    program = tools / "hatch"
    program.write_text(
        f'#!/bin/sh\necho "$@" >> {log}\n'
        'if [ "$1 $2" = "env show" ]; then echo \'{"default": {}}\'; '
        f'elif [ "$1 $2" = "env find" ]; then echo {env}; fi\n',
        encoding="utf-8",
    )
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    checks = doctor.project_checks(project, dirs, start=False, clients=False)
    failed = [check for check in checks if check.status == doctor.FAIL]
    assert not log.exists()
    assert (
        "so it is run only when you ask: `fachwerk-mcp doctor --hatch`"
        in failed[0].text
    )
    asked = doctor.project_checks(project, dirs, start=False, clients=False, hatch=True)
    failed = [check for check in asked if check.status == doctor.FAIL]
    assert any(f'init --python "{python}"' in step for step in failed[0].fix)
    assert "env show" in log.read_text(encoding="utf-8")
    assert main(["doctor", "--hatch", "--no-start", "--project", str(project)]) == 1


def test_no_start_does_not_ask_claude_code_because_that_starts_the_server(
    project: Path, dirs: Dirs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`claude mcp get` health-checks the entry, which starts the server: with `--no-start` it is not run."""
    folder = tmp_path / "bin"
    folder.mkdir()
    log = tmp_path / "claude.log"
    script = folder / "claude"
    script.write_text(f'#!/bin/sh\necho "$@" >> {log}\nexit 1\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    checks = doctor.project_checks(project, dirs, start=False)
    assert not log.exists()
    assert any("claude-code was not asked (--no-start)" in c.text for c in checks)
    doctor.project_checks(project, dirs, start=True)
    assert "mcp get" in log.read_text(encoding="utf-8")


def test_a_dangling_interpreter_gives_one_failure_not_two(
    project: Path, dirs: Dirs
) -> None:
    python = project / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.symlink_to(project / "gone")
    checks = doctor.project_checks(project, dirs, start=False)
    assert sum(check.status == doctor.FAIL for check in checks) == 1


def test_an_activated_environment_is_a_note_that_names_the_one_it_passes_over(
    project: Path, dirs: Dirs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other"
    venv.create(other, with_pip=False)
    venv.create(project / ".venv", with_pip=False)
    monkeypatch.setenv("VIRTUAL_ENV", str(other))
    checks = doctor.project_checks(project, dirs, start=False)
    notes = [c for c in checks if "the activated one" in c.text]
    assert len(notes) == 1
    assert notes[0].status == doctor.NOTE
    assert "which is passed over" in notes[0].text
    assert str(project / ".venv" / "bin" / "python") in " ".join(notes[0].fix)
    assert doctor.FAIL not in statuses(checks)


def test_init_on_a_terminal_lets_the_user_fix_an_activated_environment(
    project: Path,
    dirs: Dirs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    other = tmp_path / "other"
    venv.create(other, with_pip=False)
    venv.create(project / ".venv", with_pip=False)
    monkeypatch.setenv("VIRTUAL_ENV", str(other))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg" / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg" / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg" / "cache"))
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _question: "2")
    assert main(["init", "cursor", "--project", str(project), "--no-check"]) == 0
    out = capsys.readouterr().out
    assert "activated where it starts" in out
    found = project_environment(
        project,
        {},
        global_file=dirs.config_file,
        project_file=dirs.project_config(project),
    )
    assert (found.python, found.kind) == (
        str(project / ".venv" / "bin" / "python"),
        "setting",
    )


def test_init_json_names_the_environment_and_how_it_was_found(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    venv.create(project / ".venv", with_pip=False)
    main(["init", "cursor", "--json", "--no-check", "--project", str(project)])
    data = json.loads(capsys.readouterr().out)
    assert data["environment"]["python"].endswith("/.venv/bin/python")
    assert data["environment"]["found_by"] == "venv"
    assert data["environment"]["passed_over"] == ""


def test_packages_that_only_tests_or_docs_import_are_a_note_not_a_warning(
    project: Path, dirs: Dirs
) -> None:
    venv.create(project / ".venv", with_pip=False)
    (project / "app.py").write_text("import yy_core_missing\n", encoding="utf-8")
    (project / "tests").mkdir()
    (project / "tests" / "test_a.py").write_text(
        "import zz_side_missing\n", encoding="utf-8"
    )
    (project / "doc").mkdir()
    (project / "doc" / "conf.py").write_text(
        "import qq_doc_missing\n", encoding="utf-8"
    )
    checks = doctor.project_checks(project, dirs, start=False)
    warned = [c for c in checks if c.status == doctor.WARN and "package(s)" in c.text]
    noted = [c for c in checks if c.status == doctor.NOTE and "package(s)" in c.text]
    assert len(warned) == 1
    assert "yy_core_missing" in warned[0].text
    assert "zz_side_missing" not in warned[0].text
    assert len(noted) == 1
    assert "zz_side_missing (tests/test_a.py)" in noted[0].text
    assert "qq_doc_missing (doc/conf.py)" in noted[0].text
    assert "only if you want those files checked fully" in noted[0].fix[0]


def test_only_side_packages_missing_leaves_no_warning(
    project: Path, dirs: Dirs
) -> None:
    venv.create(project / ".venv", with_pip=False)
    (project / "tests").mkdir()
    (project / "tests" / "test_a.py").write_text(
        "import zz_side_missing\n", encoding="utf-8"
    )
    checks = doctor.project_checks(project, dirs, start=False, clients=False)
    assert doctor.WARN not in statuses(checks)
    assert doctor.FAIL not in statuses(checks)


def test_test_and_tooling_files_anywhere_count_as_side_files(
    project: Path, dirs: Dirs
) -> None:
    venv.create(project / ".venv", with_pip=False)
    (project / "src" / "pkg").mkdir(parents=True)
    files = {
        "conftest.py": "import zz_conftest_missing\n",
        "noxfile.py": "import zz_nox_missing\n",
        "src/pkg/test_foo.py": "import zz_testfile_missing\n",
        "src/pkg/foo_test.py": "import zz_suffix_missing\n",
    }
    for name, text in files.items():
        (project / name).write_text(text, encoding="utf-8")
    checks = doctor.project_checks(project, dirs, start=False, clients=False)
    assert doctor.WARN not in statuses(checks)
    noted = [c for c in checks if c.status == doctor.NOTE and "package(s)" in c.text]
    assert len(noted) == 1
    assert "zz_testfile_missing" in noted[0].text


def test_a_hatch_project_with_its_own_venv_is_told_to_install_into_that_venv(
    project: Path, dirs: Dirs
) -> None:
    venv.create(project / ".venv", with_pip=False)
    (project / "pyproject.toml").write_text(
        '[project]\nname = "x"\n\n[tool.hatch.envs.default]\ndependencies = ["pytest"]\n',
        encoding="utf-8",
    )
    (project / "app.py").write_text("import yy_core_missing\n", encoding="utf-8")
    checks = doctor.project_checks(project, dirs, start=False)
    warned = [c for c in checks if c.status == doctor.WARN and "package(s)" in c.text]
    assert len(warned) == 1
    assert "hatch env show" not in " ".join(warned[0].fix)
    assert "-m pip install" in " ".join(warned[0].fix)


def test_advice_names_the_command_the_way_it_runs_on_this_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever started it with `uvx fachwerk-mcp init` has no `fachwerk-mcp` on the search path, so advice names `uvx fachwerk-mcp ...`; with the program on the path it stays as written."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("uvx",):
        (tools / name).write_text("#!/bin/sh\n", encoding="utf-8")
        (tools / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(tools))
    text = "run `fachwerk-mcp init cursor` and `uvx fachwerk-mcp doctor`; fachwerk-mcp 0.4.0 is not usable; /x/bin/fachwerk-mcp stdio"
    out = real_runnable(text)
    assert "`uvx fachwerk-mcp init cursor`" in out
    assert "`uvx fachwerk-mcp doctor`" in out
    assert "uvx uvx" not in out
    assert "fachwerk-mcp 0.4.0 is not usable" in out
    assert "/x/bin/fachwerk-mcp stdio" in out
    (tools / "fachwerk-mcp").write_text("#!/bin/sh\n", encoding="utf-8")
    (tools / "fachwerk-mcp").chmod(0o755)
    assert real_runnable(text) == text
    (tools / "fachwerk-mcp").unlink()
    (tools / "uvx").unlink()
    assert real_runnable(text) == text
