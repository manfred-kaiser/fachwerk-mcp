# Copyright 2026 The Fachwerk authors. Released under the MIT license.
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
    assert setting(report, "gate_mode").source == "default"
    assert setting(report, "language_server").value == "on"
    assert setting(report, "test_runner") == effective.Setting(
        "test_runner",
        "pytest",
        "detected",
    )
    assert setting(report, "python").source == "default"
    assert setting(report, "gate_profile").note.endswith(
        "not confirmed by the user yet",
    )
    assert not report.questions


def test_a_user_value_wins_and_says_user(dirs: Dirs, project: Path) -> None:
    store.SettingsFile(dirs.project_config(project)).apply(
        {
            ("ignore",): ["gen/"],
            ("code_gate", "mode"): "strict",
            ("test_runner",): "unittest",
        },
    )
    report = effective.compute(project, dirs)
    assert setting(report, "ignore") == effective.Setting("ignore", "gen/", "user")
    assert setting(report, "gate_mode") == effective.Setting(
        "gate_mode",
        "strict",
        "user",
    )
    assert setting(report, "test_command") == effective.Setting(
        "test_command",
        "python -m unittest",
        "user",
        "of the runner",
    )


def test_the_global_gate_table_counts_as_user_and_confirms_the_profile(
    dirs: Dirs,
    project: Path,
) -> None:
    dirs.config.mkdir(parents=True)
    dirs.config_file.write_text('[code_gate]\nprofile = "project"\nchosen = true\n')
    report = effective.compute(project, dirs)
    assert setting(report, "gate_profile").value == "project"
    assert setting(report, "gate_profile").source == "user"
    assert "not confirmed" not in setting(report, "gate_profile").note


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
        '[tool.fachwerk-mcp]\ngate_mode = "off"\ntest_command = "make test"\n',
    )
    report = effective.compute(project, dirs)
    assert setting(report, "gate_mode").source == "default"
    assert setting(report, "gate_mode").value == "normal"
    asked = {q.key: q for q in report.questions}
    assert asked["gate_mode"].candidates == ("off",)
    assert "only the user can confirm" in asked["gate_mode"].evidence[0]
    # such a question names no assumption in other tools
    assert effective.assumptions(report, ["gate_mode", "test_command"]) == []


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
