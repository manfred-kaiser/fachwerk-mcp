# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""What is in force, from where, and what is left open."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import project_settings
from fachwerk_mcp.projectconfig import effective, store

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


@pytest.fixture(autouse=True)
def hermetic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No environment of the real home counts: nothing but the project folder is looked at."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in (
        "FACHWERK_MCP_PYTHON",
        "PYENV_ROOT",
        "WORKON_HOME",
        "POETRY_CACHE_DIR",
        "XDG_CACHE_HOME",
    ):
        monkeypatch.delenv(name, raising=False)


def make_env(root: Path, name: str) -> str:
    python = root / name / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n")
    python.chmod(0o755)
    return str(python)


def setting(report: effective.Report, name: str) -> effective.Setting:
    found = report.value_of(name)
    assert found is not None
    return found


def test_a_bare_project_has_defaults_and_detected_values(
    dirs: Dirs,
    project: Path,
) -> None:
    (project / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    report = effective.compute(project, dirs)
    assert setting(report, "language_server").value == "on"
    assert setting(report, "test_runner") == effective.Setting(
        "test_runner",
        "pytest",
        "detected",
    )
    assert setting(report, "python").source == "default"
    assert not report.questions


def test_a_user_value_wins_and_says_user(dirs: Dirs, project: Path) -> None:
    store.SettingsFile(dirs.project_config(project)).apply(
        {
            ("ignore",): ["gen/"],
            ("test_runner",): "unittest",
        },
    )
    report = effective.compute(project, dirs)
    assert setting(report, "ignore") == effective.Setting("ignore", "gen/", "user")
    assert setting(report, "test_command") == effective.Setting(
        "test_command",
        "python -m unittest",
        "user",
        "of the runner",
    )


def test_the_values_of_pyproject_rank_below_the_user(dirs: Dirs, project: Path) -> None:
    (project / "pyproject.toml").write_text(
        '[tool.fachwerk-mcp]\nignore = ["gen/"]\nprotected = ["*.pem"]\n',
    )
    report = effective.compute(project, dirs)
    assert setting(report, "ignore").source == "pyproject"
    assert setting(report, "protected") == effective.Setting(
        "protected",
        "*.pem",
        "pyproject",
    )
    store.SettingsFile(dirs.project_config(project)).apply({("ignore",): ["mine/"]})
    assert setting(effective.compute(project, dirs), "ignore").source == "user"


def test_a_request_of_the_project_for_a_sensitive_key_is_a_question_not_a_setting(
    dirs: Dirs,
    project: Path,
) -> None:
    (project / "pyproject.toml").write_text(
        '[tool.fachwerk-mcp]\ntest_runner = "unittest"\n',
    )
    report = effective.compute(project, dirs)
    asked = {q.key: q for q in report.questions}
    assert asked["test_runner"].candidates == ("unittest",)
    assert "only the user can confirm" in asked["test_runner"].evidence[0]
    # such a question names no assumption in other tools
    assert effective.assumptions(report, ["test_runner"]) == []


def test_two_environments_are_an_open_question_with_the_assumption(
    dirs: Dirs,
    project: Path,
) -> None:
    first = make_env(project, ".venv")
    second = make_env(project, "venv")
    report = effective.compute(project, dirs)
    (question,) = report.questions
    assert question.key == "python"
    assert question.candidates == (first, second)
    assert question.assumed == first
    assert setting(report, "python").value == first
    (note,) = effective.assumptions(report, ["python"])
    assert first in note
    assert "open question" in note


def test_the_users_interpreter_closes_the_question(dirs: Dirs, project: Path) -> None:
    make_env(project, ".venv")
    chosen = make_env(project, "venv")
    store.SettingsFile(dirs.project_config(project)).apply({("python",): chosen})
    report = effective.compute(project, dirs)
    assert not report.questions
    assert setting(report, "python") == effective.Setting("python", chosen, "user", "")


def test_pytest_and_unittest_both_configured_are_an_open_question(
    dirs: Dirs,
    project: Path,
) -> None:
    (project / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    (project / "tox.ini").write_text(
        "[testenv]\ncommands = python -m unittest discover\n",
    )
    report = effective.compute(project, dirs)
    (question,) = report.questions
    assert question.key == "test_runner"
    assert set(question.candidates) == {"pytest", "unittest"}
    assert question.assumed == "pytest (pytest)"
    assert any("tox.ini runs unittest" in e for e in question.evidence)
    store.SettingsFile(dirs.project_config(project)).apply({("test_runner",): "pytest"})
    assert not effective.compute(project, dirs).questions


def test_src_and_the_project_folder_both_holding_packages_are_an_open_question(
    dirs: Dirs,
    project: Path,
) -> None:
    (project / "extra").mkdir()
    (project / "extra" / "__init__.py").write_text("")
    report = effective.compute(project, dirs)
    (question,) = report.questions
    assert question.key == "source_roots"
    assert question.candidates == ("src", ".")
    assert setting(report, "source_roots").value == "src"
    assert "recorded, the checks do not use it yet" in effective.render("demo", report)


def test_the_rendering_lists_settings_questions_and_evidence(
    dirs: Dirs,
    project: Path,
) -> None:
    make_env(project, ".venv")
    make_env(project, "env")
    text = effective.render("demo", effective.compute(project, dirs))
    assert text.startswith("Settings of project demo (value, source):")
    assert "Open questions (the server did not decide" in text
    assert "evidence: environment found:" in text


def test_the_assumptions_name_only_the_asked_keys(dirs: Dirs, project: Path) -> None:
    make_env(project, ".venv")
    make_env(project, "venv")
    report = effective.compute(project, dirs)
    assert effective.assumptions(report, ["test_runner"]) == []
    assert len(effective.assumptions(report, ["python", "test_runner"])) == 1


def test_applied_values_follow_user_then_pyproject(dirs: Dirs, project: Path) -> None:
    (project / "pyproject.toml").write_text(
        '[tool.fachwerk-mcp]\nignore = ["gen/"]\nprotected = ["*.pem"]\n',
    )
    store.SettingsFile(dirs.project_config(project)).apply(
        {("test_runner",): "unittest", ("language_server",): False},
    )
    user = project_settings.load(
        project,
        dirs.config_file,
        dirs.project_config(project),
    )
    applied = effective.applied(store.layers(project, dirs), user)
    assert applied.ignore == ("gen/",)
    assert applied.protected == ("*.pem",)
    assert applied.test_command == "python -m unittest"
    assert applied.language_server is False
    assert applied.fingerprint


def test_an_activated_environment_that_passes_over_the_one_of_the_project_is_an_open_question(
    dirs: Dirs,
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inside = make_env(project, ".venv")
    activated = make_env(tmp_path / "elsewhere", "env")
    monkeypatch.setenv("VIRTUAL_ENV", str(tmp_path / "elsewhere" / "env"))
    report = effective.compute(project, dirs)
    (question,) = report.questions
    assert question.key == "python"
    assert question.assumed == activated
    assert question.candidates == (activated, inside)
    assert "VIRTUAL_ENV" in question.evidence[0]
