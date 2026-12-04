# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The environment for a program in the interpreter of a project: the paths of the server's own installation are removed, the rest stays."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from fachwerk_mcp.code import clean_env, tool_run

PACKAGE_FOLDER = Path(clean_env.__file__).resolve().parents[2]


def make_venv(folder: Path) -> str:
    """Create a fake virtual environment (`pyvenv.cfg` and an interpreter file) and return its python."""
    python = folder / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    (folder / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    return str(python)


def join(*entries: object) -> str:
    return os.pathsep.join(str(e) for e in entries)


@pytest.fixture
def server_venv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make the server look like it runs in a virtual environment below `tmp_path`."""
    prefix = tmp_path / "server-venv"
    (prefix / "lib" / "site-packages").mkdir(parents=True)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    return prefix.resolve()


@pytest.fixture
def no_server_venv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "base_prefix", sys.prefix)


@pytest.mark.usefixtures("no_server_venv")
def test_the_package_folder_is_removed_and_a_user_entry_stays(tmp_path: Path) -> None:
    mine = tmp_path / "src"
    mine.mkdir()
    assert clean_env.strip_server_paths(join(PACKAGE_FOLDER, mine)) == str(mine)
    assert clean_env.strip_server_paths(join(mine, PACKAGE_FOLDER)) == str(mine)


@pytest.mark.usefixtures("no_server_venv")
def test_an_empty_rest_is_an_empty_text() -> None:
    assert clean_env.strip_server_paths(str(PACKAGE_FOLDER)) == ""
    assert clean_env.strip_server_paths("") == ""


@pytest.mark.usefixtures("no_server_venv")
def test_an_entry_is_compared_as_a_path_not_as_a_text(tmp_path: Path) -> None:
    sibling = Path(f"{PACKAGE_FOLDER}-other")
    link = tmp_path / "link"
    link.symlink_to(PACKAGE_FOLDER)
    assert clean_env.strip_server_paths(join(sibling)) == str(sibling)
    assert clean_env.strip_server_paths(join(f"{PACKAGE_FOLDER}/", link)) == ""
    assert (
        clean_env.strip_server_paths(f"{PACKAGE_FOLDER}/../{PACKAGE_FOLDER.name}") == ""
    )


def test_in_a_virtual_environment_everything_below_the_prefix_goes(
    tmp_path: Path, server_venv: Path
) -> None:
    mine = tmp_path / "src"
    other = tmp_path / "server-venv-not"
    result = clean_env.strip_server_paths(
        join(
            server_venv / "lib" / "site-packages",
            server_venv,
            mine,
            other,
            PACKAGE_FOLDER,
        )
    )
    assert result == join(mine, other)


@pytest.mark.usefixtures("no_server_venv")
def test_outside_of_a_virtual_environment_the_prefix_stays() -> None:
    below = Path(sys.prefix) / "lib" / "something"
    assert clean_env.strip_server_paths(str(below)) == str(below)
    assert clean_env.server_folders() == (PACKAGE_FOLDER,)


def test_server_folders_name_the_prefix_of_a_virtual_environment(
    server_venv: Path,
) -> None:
    assert clean_env.server_folders() == (PACKAGE_FOLDER, server_venv)


def test_home_and_startup_are_always_removed(tmp_path: Path) -> None:
    env = clean_env.for_python(
        {"PYTHONHOME": "/x", "PYTHONSTARTUP": "/y", "PATH": "/bin", "HOME": "/h"},
        str(tmp_path / "python"),
    )
    assert env == {"PATH": "/bin", "HOME": "/h"}


@pytest.mark.usefixtures("no_server_venv")
def test_pythonpath_is_cleaned_and_deleted_when_nothing_remains(tmp_path: Path) -> None:
    mine = tmp_path / "src"
    mine.mkdir()
    kept = clean_env.for_python({"PYTHONPATH": join(PACKAGE_FOLDER, mine)}, "")
    assert kept["PYTHONPATH"] == str(mine)
    gone = clean_env.for_python({"PYTHONPATH": str(PACKAGE_FOLDER)}, "")
    assert "PYTHONPATH" not in gone


def test_the_virtual_environment_of_the_target_is_set(tmp_path: Path) -> None:
    python = make_venv(tmp_path / "project-venv")
    env = clean_env.for_python({"VIRTUAL_ENV": "/server/venv"}, python)
    assert env["VIRTUAL_ENV"] == str(tmp_path / "project-venv")


@pytest.mark.parametrize("python", ["", "python3", "/usr/bin/python3"])
def test_a_target_without_a_virtual_environment_gets_no_variable(
    python: str,
) -> None:
    assert "VIRTUAL_ENV" not in clean_env.for_python(
        {"VIRTUAL_ENV": "/server/venv"}, python
    )


def test_the_user_site_is_not_hidden(tmp_path: Path) -> None:
    env = clean_env.for_python({"PYTHONUSERBASE": "/u"}, make_venv(tmp_path / "v"))
    assert "PYTHONNOUSERSITE" not in env
    assert env["PYTHONUSERBASE"] == "/u"


def test_the_given_mapping_is_not_changed() -> None:
    given = {"PYTHONHOME": "/x", "VIRTUAL_ENV": "/v"}
    clean_env.for_python(given, "")
    assert given == {"PYTHONHOME": "/x", "VIRTUAL_ENV": "/v"}


@pytest.mark.usefixtures("no_server_venv")
def test_the_own_process_is_cleaned_in_place(tmp_path: Path) -> None:
    mine = tmp_path / "src"
    environ = {
        "PYTHONPATH": join(PACKAGE_FOLDER, mine),
        "PYTHONHOME": "/x",
        "VIRTUAL_ENV": "/keep",
    }
    clean_env.clean_own_process(environ)
    assert environ == {"PYTHONPATH": str(mine), "VIRTUAL_ENV": "/keep"}


@pytest.mark.usefixtures("no_server_venv")
def test_a_tool_run_gets_the_cleaned_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = tmp_path / "src"
    python = make_venv(tmp_path / "project-venv")
    monkeypatch.setenv("PYTHONPATH", join(PACKAGE_FOLDER, mine))
    monkeypatch.setenv("VIRTUAL_ENV", "/server/venv")
    env = tool_run.tool_env({"A": "b"}, python)
    assert env["PYTHONPATH"] == str(mine)
    assert env["VIRTUAL_ENV"] == str(tmp_path / "project-venv")
    assert env["A"] == "b"
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    # without an interpreter the environment of the server is taken as it is
    plain = tool_run.tool_env()
    assert plain["PYTHONPATH"] == join(PACKAGE_FOLDER, mine)
    assert plain["VIRTUAL_ENV"] == "/server/venv"


@pytest.mark.usefixtures("no_server_venv")
def test_a_server_from_a_source_folder_keeps_the_path_of_the_project(
    tmp_path: Path,
) -> None:
    """A server started from its source folder (`PYTHONPATH=src`, no venv) loses that entry; the `src` of the project stays."""
    project_src = tmp_path / "project" / "src"
    project_src.mkdir(parents=True)
    env = clean_env.for_python({"PYTHONPATH": join(PACKAGE_FOLDER, project_src)}, "")
    assert env["PYTHONPATH"] == str(project_src)
