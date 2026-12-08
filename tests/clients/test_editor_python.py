# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The environment an editor selected for a folder is read from its storage and only ever reported."""

from __future__ import annotations

import gc
import json
import os
import sqlite3
import venv
import warnings
from pathlib import Path

import pytest

from fachwerk_mcp import cli, doctor
from fachwerk_mcp.cli import main
from fachwerk_mcp.clients import editor_python, wrapup
from fachwerk_mcp.code.env import PythonEnv
from fachwerk_mcp.storage.dirs import Dirs


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    venv.create(folder / ".venv", with_pip=False)
    return folder


@pytest.fixture(autouse=True)
def claude_extension() -> Path:
    """Install the Claude Code extension in the editor of the (empty) home folder, so that what the editor selected counts."""
    folder = Path.home() / ".vscode-oss" / "extensions" / "anthropic.claude-code-1.0.0"
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def editor_python_path(tmp_path: Path) -> str:
    """Create an environment outside the project that the editor can have selected."""
    venv.create(tmp_path / "chosen", with_pip=False)
    return str(tmp_path / "chosen" / "bin" / "python")


def store(
    project: Path,
    python: str,
    *,
    in_envs: str = "",
    editor: str = "VSCodium",
    uri: str = "",
    name: str = "0123abcd",
    kind: str = "",
) -> Path:
    """Write the state database of a workspace of an editor the way the Python extensions keep it (`kind`: the `type` the Python extension stores with the choice); return it."""
    base = Path(os.environ["XDG_CONFIG_HOME"]) / editor / "User" / "workspaceStorage"
    folder = base / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "workspace.json").write_text(
        json.dumps({"folder": uri or project.resolve().as_uri()}), encoding="utf-8"
    )
    database = folder / "state.vscdb"
    database.unlink(missing_ok=True)
    link = sqlite3.connect(database)
    link.execute(
        "CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)"
    )
    choice = {"path": python, **({"type": kind} if kind else {})}
    last = {f"lastKnownActiveInterpreter:{project.resolve()}": choice}
    link.execute(
        "INSERT INTO ItemTable VALUES (?, ?)", ("ms-python.python", json.dumps(last))
    )
    if in_envs:
        chosen = {
            "ms-python.vscode-python-envs:venv:WORKSPACE_SELECTED": {
                str(project.resolve()): in_envs
            }
        }
        link.execute(
            "INSERT INTO ItemTable VALUES (?, ?)",
            ("ms-python.vscode-python-envs", json.dumps(chosen)),
        )
    link.commit()
    link.close()
    return database


def test_both_extensions_are_read_and_the_python_extension_comes_first(
    project: Path, editor_python_path: str
) -> None:
    inside = str(project / ".venv" / "bin" / "python")
    store(project, editor_python_path, in_envs=inside)
    found = editor_python.selections(project)
    assert [item.python for item in found] == [editor_python_path, inside]
    assert found[0].editor == "VSCodium"
    assert "Python extension" in found[0].source


def test_another_folder_a_missing_interpreter_and_a_damaged_file_give_nothing(
    project: Path, tmp_path: Path, editor_python_path: str
) -> None:
    store(project, str(tmp_path / "gone" / "bin" / "python"))
    assert not editor_python.selections(project)
    database = store(project, editor_python_path)
    assert editor_python.selections(project)
    assert not editor_python.selections(tmp_path)
    database.write_bytes(b"not a database")
    assert not editor_python.selections(project)


def test_a_workspace_that_is_not_a_local_folder_is_ignored(
    project: Path, editor_python_path: str
) -> None:
    store(project, editor_python_path, uri="vscode-remote://ssh-remote+host/proj")
    assert not editor_python.selections(project)


def test_nothing_is_reported_when_the_environment_is_decided_or_the_same(
    project: Path, editor_python_path: str
) -> None:
    store(project, editor_python_path)
    own = str(project / ".venv" / "bin" / "python")
    assert editor_python.differing(project, PythonEnv(own, "venv")) is not None
    assert editor_python.differing(project, PythonEnv(own, "activated")) is not None
    assert (
        editor_python.differing(project, PythonEnv(editor_python_path, "venv")) is None
    )
    for kind in ("setting", "forced", "given"):
        assert editor_python.differing(project, PythonEnv(own, kind)) is None


def test_the_note_names_both_environments_and_the_commands(
    project: Path, editor_python_path: str
) -> None:
    store(project, editor_python_path)
    own = str(project / ".venv" / "bin" / "python")
    chosen = editor_python.differing(project, PythonEnv(own, "venv"))
    assert chosen is not None
    text, steps = editor_python.note(chosen, own)
    assert editor_python_path in text
    assert own in text
    assert "VSCodium" in text
    assert any(editor_python_path in step for step in steps)
    assert any(own in step for step in steps)


def test_init_without_a_terminal_names_the_environment_the_editor_passes_on(
    project: Path, editor_python_path: str, capsys: pytest.CaptureFixture[str]
) -> None:
    store(project, editor_python_path)
    assert main(["init", "cursor", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "Good to know:" in out
    assert "VSCodium has selected" in out
    assert editor_python_path in out


def test_init_json_names_what_the_editor_selected(
    project: Path, editor_python_path: str, capsys: pytest.CaptureFixture[str]
) -> None:
    store(project, editor_python_path)
    main(["init", "cursor", "--json", "--no-check", "--project", str(project)])
    data = json.loads(capsys.readouterr().out)
    assert data["environment"]["editor_selected"]["python"] == editor_python_path
    assert data["environment"]["editor_selected"]["editor"] == "VSCodium"


def test_doctor_reports_it_as_a_note(
    project: Path, dirs: Dirs, editor_python_path: str
) -> None:
    store(project, editor_python_path)
    checks = doctor.project_checks(project, dirs, start=False, clients=False)
    noted = [c for c in checks if "has selected" in c.text]
    assert len(noted) == 1
    assert noted[0].status == doctor.NOTE


def test_init_on_a_terminal_lets_the_user_fix_the_environment_of_the_editor(
    project: Path,
    editor_python_path: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store(project, editor_python_path)
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    answers = iter(["2"])
    monkeypatch.setattr("builtins.input", lambda _question: next(answers))
    assert main(["init", "cursor", "--project", str(project), "--no-check"]) == 0
    out = capsys.readouterr().out
    assert "has selected it for this folder" in out
    own = wrapup.environment_of(Dirs.from_environment(dict(os.environ)), project)
    assert own.python == str(project / ".venv" / "bin" / "python")
    assert own.kind == "setting"


def test_the_environments_extension_answers_first_when_the_editor_uses_it(
    project: Path, editor_python_path: str
) -> None:
    inside = str(project / ".venv" / "bin" / "python")
    store(project, editor_python_path, in_envs=inside)
    settings = (
        Path(os.environ["XDG_CONFIG_HOME"]) / "VSCodium" / "User" / "settings.json"
    )
    settings.write_text(
        '{\n  // the new extension\n  "python.useEnvironmentsExtension": true\n}\n',
        encoding="utf-8",
    )
    found = editor_python.selections(project)
    assert [item.python for item in found] == [inside, editor_python_path]


def test_the_note_names_the_setting_of_the_extension_and_the_way_to_select(
    project: Path, editor_python_path: str
) -> None:
    store(project, editor_python_path)
    own = str(project / ".venv" / "bin" / "python")
    chosen = editor_python.differing(project, PythonEnv(own, "venv"))
    assert chosen is not None
    text, steps = editor_python.note(chosen, own)
    assert "claudeCode.usePythonEnvironment" in text
    assert any("Select Interpreter" in step for step in steps)


def test_the_newest_workspace_of_a_folder_comes_first(
    project: Path, tmp_path: Path, editor_python_path: str
) -> None:
    venv.create(tmp_path / "other", with_pip=False)
    other = str(tmp_path / "other" / "bin" / "python")
    old = store(project, other, name="aaaa")
    new = store(project, editor_python_path, name="zzzz")
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (2_000_000, 2_000_000))
    assert editor_python.selections(project)[0].python == editor_python_path
    os.utime(old, (3_000_000, 3_000_000))
    assert editor_python.selections(project)[0].python == other


def test_many_workspaces_are_all_looked_at(
    project: Path, editor_python_path: str
) -> None:
    base = (
        Path(os.environ["XDG_CONFIG_HOME"]) / "VSCodium" / "User" / "workspaceStorage"
    )
    for number in range(3200):
        folder = base / f"h{number:05d}"
        folder.mkdir(parents=True)
        (folder / "workspace.json").write_text(
            json.dumps({"folder": f"file:///elsewhere/{number}"}), encoding="utf-8"
        )
    store(project, editor_python_path, name="zzzz")
    assert editor_python.selections(project)[0].python == editor_python_path


def test_reading_leaves_no_file_beside_the_database_of_the_editor(
    project: Path, editor_python_path: str
) -> None:
    database = store(project, editor_python_path)
    before = sorted(path.name for path in database.parent.iterdir())
    assert editor_python.selections(project)
    assert sorted(path.name for path in database.parent.iterdir()) == before


def test_python_and_python3_of_one_environment_are_the_same(
    project: Path,
) -> None:
    inside = project / ".venv" / "bin"
    store(project, str(inside / "python3"))
    assert (
        editor_python.differing(project, PythonEnv(str(inside / "python"), "venv"))
        is None
    )


def test_a_system_python_is_no_environment_the_extension_activates(
    project: Path, editor_python_path: str
) -> None:
    store(project, editor_python_path, kind="Global")
    assert not editor_python.selections(project)
    store(project, editor_python_path, kind="Virtual")
    assert editor_python.selections(project)


def test_the_extension_setting_that_switches_it_off_silences_the_note(
    project: Path, editor_python_path: str
) -> None:
    store(project, editor_python_path)
    settings = project / ".vscode"
    settings.mkdir()
    (settings / "settings.json").write_text(
        '{\n  // off\n  "claudeCode.usePythonEnvironment": false,\n}\n',
        encoding="utf-8",
    )
    assert not editor_python.selections(project)


def test_reading_a_database_closes_it(project: Path, editor_python_path: str) -> None:
    store(project, editor_python_path)
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        assert editor_python.selections(project)
        gc.collect()


def test_nothing_is_reported_without_the_claude_code_extension(
    project: Path, editor_python_path: str, claude_extension: Path
) -> None:
    store(project, editor_python_path)
    own = str(project / ".venv" / "bin" / "python")
    assert editor_python.differing(project, PythonEnv(own, "venv")) is not None
    claude_extension.rmdir()
    assert editor_python.differing(project, PythonEnv(own, "venv")) is None
