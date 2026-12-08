# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The parts of `init` that are not about a client: choosing the Python of the project and the closing lines."""

from __future__ import annotations

import sys
import venv
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp import doctor
from fachwerk_mcp.clients import install, wrapup
from tests.envs import fake_python

if TYPE_CHECKING:
    from collections.abc import Callable

    from fachwerk_mcp.storage.dirs import Dirs


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    return folder


def answers(*given: str) -> tuple[list[str], list[str], Callable[[str], str]]:
    """Return the questions asked, the lines said, and an `ask` that gives the answers in turn (then the input ends)."""
    asked: list[str] = []
    said: list[str] = []
    queue = iter(given)

    def ask(question: str) -> str:
        asked.append(question)
        try:
            return next(queue)
        except StopIteration:
            raise EOFError from None

    return asked, said, ask


def test_choosing_none_returns_nothing(project: Path, dirs: Dirs) -> None:
    asked, said, ask = answers("2")
    assert wrapup.choose_python(dirs, project, ask, said.append) is None
    assert any("type the path" in line for line in said)
    assert len(asked) == 1


def test_a_typed_path_is_asked_again_until_it_names_a_python(
    project: Path, dirs: Dirs, tmp_path: Path
) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    asked, said, ask = answers("1", str(folder), sys.executable)
    chosen = wrapup.choose_python(dirs, project, ask, said.append)
    assert chosen == Path(sys.executable)
    assert any("folder without a Python program" in line for line in said)
    assert len(asked) == 3


def test_a_wrong_number_is_asked_again_and_the_end_of_the_input_chooses_nothing(
    project: Path, dirs: Dirs
) -> None:
    _asked, said, ask = answers("7")
    assert wrapup.choose_python(dirs, project, ask, said.append) is None
    assert any("number from 1 to 2" in line for line in said)


@pytest.fixture
def hatch_project(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Create a hatch project with one environment that exists, and a `hatch` on the search path that lists it and records every call."""
    (project / "pyproject.toml").write_text(
        '[project]\nname = "x"\n\n[tool.hatch.envs.default]\ndependencies = ["pytest"]\n',
        encoding="utf-8",
    )
    env = tmp_path / "envs" / "default"
    fake_python(env)
    tools = tmp_path / "tools"
    tools.mkdir()
    program = tools / "hatch"
    program.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> {tmp_path / "hatch.log"}\n'
        'if [ "$1 $2" = "env show" ]; then\n'
        '  echo \'{"default": {"dependencies": ["pytest"]}}\'\n'
        'elif [ "$1 $2" = "env find" ]; then\n'
        f"  echo {env}\n"
        "fi\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    return project


def test_hatch_is_run_only_after_the_user_agrees(
    hatch_project: Path, dirs: Dirs, tmp_path: Path
) -> None:
    log = tmp_path / "hatch.log"
    asked, said, ask = answers("n", "2")
    assert wrapup.choose_python(dirs, hatch_project, ask, said.append) is None
    assert "Let hatch list its environments?" in asked[0]
    assert any("can run the code of its plugins" in line for line in said)
    assert not log.exists()
    assert not any("hatch environment default" in line for line in said)
    asked, said, ask = answers("y", "1")
    chosen = wrapup.choose_python(dirs, hatch_project, ask, said.append)
    assert chosen == tmp_path / "envs" / "default" / "bin" / "python"
    assert any("hatch environment default" in line for line in said)
    assert "env show" in log.read_text(encoding="utf-8")


def test_the_flag_lets_hatch_run_without_the_question(
    hatch_project: Path, dirs: Dirs
) -> None:
    asked, said, ask = answers("1")
    chosen = wrapup.choose_python(dirs, hatch_project, ask, said.append, hatch=True)
    assert chosen is not None
    assert len(asked) == 1
    assert "Choose 1-" in asked[0]


def test_the_question_names_what_makes_hatch_run_code_of_the_project(
    hatch_project: Path, dirs: Dirs
) -> None:
    with (hatch_project / "pyproject.toml").open("a", encoding="utf-8") as stream:
        stream.write('\n[tool.hatch.env.collectors.custom]\npath = "c.py"\n')
    _asked, said, ask = answers("n", "")
    wrapup.choose_python(dirs, hatch_project, ask, said.append)
    assert any("custom environment collector" in line for line in said)


def test_the_python_is_remembered_outside_the_project(
    project: Path, dirs: Dirs
) -> None:
    worked, line = wrapup.remember_python(
        dirs, project, Path(sys.executable), dry_run=False
    )
    assert worked
    assert str(dirs.project_config(project)) in line
    assert dirs.project_config(project).is_file()
    assert not list(project.glob("*.toml"))
    assert wrapup.environment_found(dirs, project)


def test_a_dry_run_remembers_nothing_and_a_wrong_path_is_refused(
    project: Path, dirs: Dirs, tmp_path: Path
) -> None:
    worked, line = wrapup.remember_python(
        dirs, project, Path(sys.executable), dry_run=True
    )
    assert worked
    assert line.startswith("would remember")
    assert not dirs.project_config(project).exists()
    worked, line = wrapup.remember_python(
        dirs, project, tmp_path / "gone", dry_run=False
    )
    assert not worked
    assert "does not exist" in line


def test_a_program_that_is_no_python_is_refused_even_in_a_dry_run(
    project: Path, dirs: Dirs, tmp_path: Path
) -> None:
    fake = tmp_path / "bin" / "python"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    for dry_run in (True, False):
        worked, line = wrapup.remember_python(dirs, project, fake, dry_run=dry_run)
        assert not worked
        assert "does not start as a Python" in line
    assert not dirs.project_config(project).exists()


def test_the_closing_lines_say_ready_only_when_nothing_is_left(
    project: Path, dirs: Dirs, monkeypatch: pytest.MonkeyPatch
) -> None:
    done = [install.Outcome("cursor", install.STATUS_DONE, "wrote .cursor/mcp.json")]
    todo = wrapup.closing_lines(dirs, project, done)
    assert "Still to do:" in todo
    assert not any(line.startswith("Ready.") for line in todo)
    differs = [install.Outcome("cursor", install.STATUS_DIFFERS, "x")]
    monkeypatch.setattr(wrapup, "todo_and_notes", lambda *_a, **_k: ([], []))
    lines = wrapup.closing_lines(dirs, project, differs)
    assert any("init cursor --force" in line for line in lines)
    assert not any(line.startswith("Ready.") for line in lines)
    lines = wrapup.closing_lines(dirs, project, done)
    assert any(line.startswith("Ready.") for line in lines)
    unchecked = wrapup.closing_lines(dirs, project, done, check=False)
    assert not any(line.startswith("Ready.") for line in unchecked)
    assert "not checked" in unchecked[-1]
    assert wrapup.all_connected(done)
    assert not wrapup.all_connected([])
    assert not wrapup.all_connected(differs)
    assert wrapup.reload_steps(done) == [wrapup.RELOAD["cursor"]]


def test_a_note_is_shown_and_does_not_hold_back_ready(
    project: Path, dirs: Dirs, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = doctor.Check(doctor.NOTE, "an editor activates another one", ("do this",))
    monkeypatch.setattr(wrapup, "todo_and_notes", lambda *_a, **_k: ([], [note]))
    done = [install.Outcome("cursor", install.STATUS_DONE, "wrote")]
    lines = wrapup.closing_lines(dirs, project, done)
    assert "Good to know:" in lines
    assert "  - an editor activates another one" in lines
    assert "      do this" in lines
    assert any(line.startswith("Ready.") for line in lines)


def test_a_path_with_dots_is_remembered_without_them(project: Path, dirs: Dirs) -> None:
    crooked = Path(sys.executable).parent.parent / "bin" / ".." / "bin" / "python"
    worked, line = wrapup.remember_python(dirs, project, crooked, dry_run=True)
    assert worked
    assert ".." not in line


def activated_project(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str]:
    """Give the project an `.venv`, activate another environment, and return the interpreters of both (activated first)."""
    other = tmp_path / "other"
    venv.create(other, with_pip=False)
    venv.create(project / ".venv", with_pip=False)
    monkeypatch.setenv("VIRTUAL_ENV", str(other))
    return str(other / "bin" / "python"), str(project / ".venv" / "bin" / "python")


def test_an_activated_environment_is_named_and_the_one_of_the_project_offered(
    project: Path,
    dirs: Dirs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    activated, inside = activated_project(project, tmp_path, monkeypatch)
    _asked, said, ask = answers("2")
    chosen = wrapup.choose_activated(dirs, project, ask, said.append)
    assert chosen == Path(inside)
    assert any(activated in line and "VIRTUAL_ENV" in line for line in said)
    assert any(inside in line for line in said)
    _asked, said, ask = answers("1")
    assert wrapup.choose_activated(dirs, project, ask, said.append) == Path(activated)


def test_keeping_the_activated_environment_changes_nothing(
    project: Path,
    dirs: Dirs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    activated_project(project, tmp_path, monkeypatch)
    for answer in ("4", ""):
        _asked, said, ask = answers(answer)
        assert wrapup.choose_activated(dirs, project, ask, said.append) is None


def test_nothing_is_asked_when_the_environment_is_not_an_activated_one(
    project: Path, dirs: Dirs, monkeypatch: pytest.MonkeyPatch
) -> None:
    venv.create(project / ".venv", with_pip=False)
    asked, said, ask = answers("1")
    assert wrapup.choose_activated(dirs, project, ask, said.append) is None
    assert not asked
    monkeypatch.setenv("VIRTUAL_ENV", str(project / ".venv"))
    assert wrapup.choose_activated(dirs, project, ask, said.append) is None
    assert not asked


def test_nothing_is_asked_when_a_setting_exists(
    project: Path,
    dirs: Dirs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    activated, inside = activated_project(project, tmp_path, monkeypatch)
    wrapup.remember_python(dirs, project, Path(inside), dry_run=False)
    asked, said, ask = answers("1")
    assert wrapup.choose_activated(dirs, project, ask, said.append) is None
    assert not asked
    assert wrapup.environment_of(dirs, project).python == inside
    assert activated != inside


def test_a_program_that_ignores_its_arguments_is_no_python(
    project: Path, dirs: Dirs, tmp_path: Path
) -> None:
    """`/bin/true` exits 0 for any arguments and a script can print anything: only a Python 3 that answers with its major version is accepted."""
    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\necho hello\n", encoding="utf-8")
    fake.chmod(0o755)
    for program in (Path("/bin/true"), fake):
        worked, line = wrapup.remember_python(dirs, project, program, dry_run=True)
        assert not worked
        assert "does not start as a Python" in line


def test_the_closing_lines_do_not_say_the_start_was_skipped(
    project: Path, dirs: Dirs
) -> None:
    """`init` starts the entries it connected itself, so the generic note about `--no-start` is not shown."""
    _todo, notes = wrapup.todo_and_notes(dirs, project)
    assert doctor.START_SKIPPED not in [note.text for note in notes]
