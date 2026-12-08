# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The Python environment of a project: found by files, in a fixed order, without running anything."""

from __future__ import annotations

import base64
import hashlib
import os
import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import env
from tests.envs import fake_python

if TYPE_CHECKING:
    from pathlib import Path


def make_env(folder: Path) -> Path:
    """Create a fake virtual environment (a `pyvenv.cfg` and a file that looks like the interpreter) and return its python."""
    return fake_python(folder, cfg=True)


class Setup:
    """A project folder, a home folder and an empty environment, all below a temporary folder."""

    def __init__(self, base: Path) -> None:
        """Create the folders below `base`."""
        self.dir = base.resolve()
        self.root = self.dir / "work" / "app"
        self.root.mkdir(parents=True)
        self.home = self.dir / "home"
        self.home.mkdir()
        self.environ: dict[str, str] = {}

    def find(self, setting: str = "") -> env.PythonEnv:
        """Find the environment of the project folder."""
        return env.find_environment(
            self.root, setting=setting, environ=self.environ, home=self.home
        )


@pytest.fixture
def setup(tmp_path: Path) -> Setup:
    return Setup(tmp_path)


def test_without_any_environment_the_python_of_the_search_path_is_named(
    setup: Setup,
) -> None:
    found = setup.find()
    assert found.kind == "path"
    assert not found.found
    assert "no project interpreter" in found.describe()
    assert found.trust_notice(setup.root) == ""


def test_dot_venv_in_the_project(setup: Setup) -> None:
    python = make_env(setup.root / ".venv")
    found = setup.find()
    assert (found.python, found.kind) == (str(python), "venv")
    assert found.found
    assert found.inside(setup.root)
    assert "only fine for a project you trust" in found.describe(setup.root)
    assert "only fine for a project you trust" in found.trust_notice(setup.root)


def test_the_description_names_the_kind_and_the_notes(setup: Setup) -> None:
    make_env(setup.root / ".venv")
    setup.environ["FACHWERK_MCP_PYTHON"] = "/nonexistent/python"
    text = setup.find().describe()
    assert "(virtual environment in the project)" in text
    assert "names no interpreter that can be run" in text


@pytest.mark.parametrize("name", ["venv", "env", ".conda"])
def test_the_other_folder_names_in_the_project(setup: Setup, name: str) -> None:
    python = make_env(setup.root / name)
    assert setup.find().python == str(python)


def test_venv_in_the_folder_above(setup: Setup) -> None:
    python = make_env(setup.root.parent / "venv")
    found = setup.find()
    assert found.python == str(python)
    assert found.inside(setup.root)


def test_a_pipenv_pointer_file_names_the_environment(setup: Setup) -> None:
    python = make_env(setup.dir / "elsewhere")
    (setup.root / ".venv").write_text(f"{setup.dir / 'elsewhere'}\n", encoding="utf-8")
    found = setup.find()
    assert (found.python, found.kind) == (str(python), "pipenv")


def test_the_lock_file_names_the_tool(setup: Setup) -> None:
    make_env(setup.root / ".venv")
    for lock, kind in (
        ("uv.lock", "uv"),
        ("poetry.lock", "poetry"),
        ("Pipfile", "pipenv"),
    ):
        (setup.root / lock).write_text("", encoding="utf-8")
        assert setup.find().kind == kind
        (setup.root / lock).unlink()


def test_the_setting_wins_over_the_variable_and_the_project(setup: Setup) -> None:
    make_env(setup.root / ".venv")
    forced = make_env(setup.dir / "forced")
    chosen = make_env(setup.dir / "chosen")
    setup.environ["FACHWERK_MCP_PYTHON"] = str(forced)
    found = setup.find()
    assert (found.python, found.kind) == (str(forced), "forced")
    found = setup.find(setting=str(chosen))
    assert (found.python, found.kind) == (str(chosen), "setting")
    assert found.trust_notice(setup.root) == ""


def test_the_old_variable_name_is_not_read(setup: Setup) -> None:
    forced = make_env(setup.dir / "forced")
    setup.environ["FACHWERK_PROJECT_PYTHON"] = str(forced)
    assert setup.find().kind == "path"


def test_the_variable_may_name_the_environment_folder(setup: Setup) -> None:
    python = make_env(setup.dir / "hatch-env")
    setup.environ["FACHWERK_MCP_PYTHON"] = str(python.parent.parent)
    found = setup.find()
    assert (found.python, found.kind) == (str(python), "forced")
    assert not found.notes


def test_a_program_that_cannot_be_run_is_no_interpreter(setup: Setup) -> None:
    python = make_env(setup.root / ".venv")
    python.chmod(0o644)
    assert env.interpreter_in(setup.root / ".venv") == ""
    assert env.named_interpreter(str(python)) == ""
    assert env.broken_environments(setup.root) == [setup.root / ".venv"]


def test_a_link_into_nowhere_is_a_broken_environment(setup: Setup) -> None:
    python = setup.root / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.symlink_to(setup.dir / "missing")
    (setup.root / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
    found = setup.find()
    assert found.kind == "path"
    assert env.broken_environments(setup.root) == [setup.root / ".venv"]


def test_a_working_environment_is_not_broken(setup: Setup) -> None:
    make_env(setup.root / ".venv")
    assert env.broken_environments(setup.root) == []


def test_a_folder_with_scripts_is_no_environment(setup: Setup) -> None:
    (setup.root / "env" / "bin").mkdir(parents=True)
    (setup.root / "env" / "bin" / "deploy.sh").write_text("", encoding="utf-8")
    assert env.broken_environments(setup.root) == []


def test_a_wrong_variable_is_named_and_the_search_goes_on(setup: Setup) -> None:
    python = make_env(setup.root / ".venv")
    setup.environ["FACHWERK_MCP_PYTHON"] = "/nonexistent/python"
    found = setup.find()
    assert found.python == str(python)
    assert (
        "FACHWERK_MCP_PYTHON names no interpreter that can be run" in found.describe()
    )


def test_a_wrong_setting_is_named_and_the_variable_is_tried(setup: Setup) -> None:
    forced = make_env(setup.dir / "forced")
    setup.environ["FACHWERK_MCP_PYTHON"] = str(forced)
    found = setup.find(setting="/nonexistent/python")
    assert (found.python, found.kind) == (str(forced), "forced")


def test_a_poetry_environment_outside_of_the_project(setup: Setup) -> None:
    digest = hashlib.sha256(os.path.normcase(str(setup.root)).encode()).digest()
    short = base64.urlsafe_b64encode(digest).decode()[:8]
    (setup.root / "pyproject.toml").write_text(
        '[tool.poetry]\nname = "My App"\n', encoding="utf-8"
    )
    base = setup.home / ".cache" / "pypoetry" / "virtualenvs"
    python = make_env(base / f"my_app-{short}-py3.12")
    found = setup.find()
    assert (found.python, found.kind) == (str(python), "poetry")
    assert not found.inside(setup.root)
    assert found.trust_notice(setup.root) == ""


def test_a_poetry_environment_in_a_cache_dir_from_the_environment(
    setup: Setup,
) -> None:
    digest = hashlib.sha256(os.path.normcase(str(setup.root)).encode()).digest()
    short = base64.urlsafe_b64encode(digest).decode()[:8]
    cache = setup.dir / "pcache"
    python = make_env(cache / "virtualenvs" / f"app-{short}-py3.13")
    setup.environ["POETRY_CACHE_DIR"] = str(cache)
    assert setup.find().python == str(python)


def test_a_pipenv_environment_outside_of_the_project(setup: Setup) -> None:
    short = base64.urlsafe_b64encode(
        hashlib.sha256(str(setup.root).encode()).digest()[:6]
    ).decode()
    python = make_env(setup.home / ".local" / "share" / "virtualenvs" / f"app-{short}")
    found = setup.find()
    assert (found.python, found.kind) == (str(python), "pipenv")


def test_a_conda_environment_named_in_environment_yml(setup: Setup) -> None:
    (setup.root / "environment.yml").write_text(
        "name: science\ndependencies: []\n", encoding="utf-8"
    )
    python = make_env(setup.home / "miniconda3" / "envs" / "science")
    found = setup.find()
    assert (found.python, found.kind) == (str(python), "conda")


def test_a_conda_environment_in_a_path_from_the_environment(setup: Setup) -> None:
    (setup.root / "environment.yaml").write_text("name: x-y.z\n", encoding="utf-8")
    python = make_env(setup.dir / "envs" / "x-y.z")
    setup.environ["CONDA_ENVS_PATH"] = str(setup.dir / "envs")
    assert setup.find().python == str(python)


def test_an_environment_yml_without_a_name_finds_nothing(setup: Setup) -> None:
    (setup.root / "environment.yml").write_text("dependencies: []\n", encoding="utf-8")
    make_env(setup.home / "miniconda3" / "envs" / "science")
    assert setup.find().kind == "path"


def test_a_pyenv_version_file(setup: Setup) -> None:
    (setup.root / ".python-version").write_text("3.12\n", encoding="utf-8")
    python = make_env(setup.home / ".pyenv" / "versions" / "3.12.4")
    found = setup.find()
    assert (found.python, found.kind) == (str(python), "pyenv")


def test_a_pyenv_version_file_with_an_exact_name(setup: Setup) -> None:
    (setup.root / ".python-version").write_text("3.12.4  # comment\n", encoding="utf-8")
    python = make_env(setup.home / ".pyenv" / "versions" / "3.12.4")
    make_env(setup.home / ".pyenv" / "versions" / "3.12.4-dev")
    assert setup.find().python == str(python)


def test_an_empty_pyenv_version_file_finds_nothing(setup: Setup) -> None:
    (setup.root / ".python-version").write_text("", encoding="utf-8")
    assert setup.find().kind == "path"


def test_the_project_wins_over_the_places_of_the_tools(setup: Setup) -> None:
    (setup.root / ".python-version").write_text("3.12\n", encoding="utf-8")
    make_env(setup.home / ".pyenv" / "versions" / "3.12.4")
    python = make_env(setup.root / ".venv")
    assert setup.find().python == str(python)


def test_inside_is_false_for_a_broken_path(setup: Setup) -> None:
    assert not env.PythonEnv("\0", "venv").inside(setup.root)
    assert not env.PythonEnv("/usr/bin/python3", "venv").inside(setup.root)


def test_a_given_interpreter_gets_no_trust_notice(setup: Setup) -> None:
    python = make_env(setup.root / ".venv")
    given = env.PythonEnv(str(python), "given")
    assert given.trust_notice(setup.root) == ""
    assert "given when the server started" in given.describe()


def test_unresolved_imports_name_the_interpreter_and_the_way_to_change_it(
    setup: Setup,
) -> None:
    python_env = env.PythonEnv("/x/venv/bin/python", "venv")
    messages = ['Import "requests" could not be resolved', "unused variable"]
    notice = env.import_notice(messages, python_env, setup.root)
    assert "1 import(s) cannot be resolved" in notice
    assert "/x/venv/bin/python" in notice
    assert "[projects." in notice
    assert "FACHWERK_MCP_PYTHON" in notice
    assert env.import_notice(["unused variable"], python_env, setup.root) == ""


def test_the_messages_of_the_checkers_are_recognised() -> None:
    messages = [
        'Cannot find implementation or library stub for module named "x"',
        "No module named 'y'",
        "module is installed, but missing library stubs",
        "fine",
    ]
    assert env.unresolved_imports(messages) == messages[:3]


def test_project_environment_uses_the_settings_files(setup: Setup) -> None:
    chosen = make_env(setup.dir / "chosen")
    other = make_env(setup.dir / "other")
    config = setup.dir / "config.toml"
    config.write_text(
        f'[projects."{setup.root}"]\npython = "{chosen}"\n', encoding="utf-8"
    )
    found = env.project_environment(setup.root, {}, global_file=config)
    assert (found.python, found.kind) == (str(chosen), "setting")
    own = setup.dir / "own.toml"
    own.write_text(f'python = "{other}"\n', encoding="utf-8")
    found = env.project_environment(
        setup.root, {}, global_file=config, project_file=own
    )
    assert found.python == str(other)


def test_each_project_has_its_own_interpreter(setup: Setup) -> None:
    second = setup.dir / "work" / "second"
    second.mkdir()
    one = make_env(setup.dir / "a")
    two = make_env(setup.dir / "b")
    config = setup.dir / "config.toml"
    config.write_text(
        f'[projects."{setup.root}"]\npython = "{one}"\n'
        f'[projects."{second}"]\npython = "{two}"\n',
        encoding="utf-8",
    )
    assert env.project_environment(setup.root, {}, global_file=config).python == str(
        one
    )
    assert env.project_environment(second, {}, global_file=config).python == str(two)


def test_project_environment_without_settings_looks_at_the_files(
    setup: Setup,
) -> None:
    python = make_env(setup.root / ".venv")
    assert env.project_environment(setup.root, setup.environ).python == str(python)


# -- the activated virtual environment (VIRTUAL_ENV) ------------------------------------------------------------


def test_an_activated_environment_outside_of_the_project_is_found(setup: Setup) -> None:
    python = make_env(setup.dir / "elsewhere" / "venv")
    setup.environ["VIRTUAL_ENV"] = str(setup.dir / "elsewhere" / "venv")
    found = setup.find()
    assert (found.python, found.kind) == (str(python), "activated")
    assert "activated virtual environment" in found.describe()


def test_the_environment_of_the_server_itself_is_ignored(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = setup.dir / "server"
    make_env(own)
    monkeypatch.setattr(sys, "prefix", str(own))
    setup.environ["VIRTUAL_ENV"] = str(own)
    assert setup.find().kind == "path"
    project = make_env(setup.root / ".venv")
    assert setup.find().python == str(project)


def test_the_setting_and_the_variable_win_over_the_activated_environment(
    setup: Setup,
) -> None:
    make_env(setup.root / ".venv")
    make_env(setup.dir / "active")
    forced = make_env(setup.dir / "forced")
    chosen = make_env(setup.dir / "chosen")
    setup.environ["VIRTUAL_ENV"] = str(setup.dir / "active")
    assert setup.find().kind == "activated"
    setup.environ["FACHWERK_MCP_PYTHON"] = str(forced)
    assert setup.find().kind == "forced"
    assert setup.find(setting=str(chosen)).kind == "setting"


def test_the_activated_environment_wins_over_the_one_in_the_project(
    setup: Setup,
) -> None:
    make_env(setup.root / ".venv")
    active = make_env(setup.dir / "active")
    setup.environ["VIRTUAL_ENV"] = str(setup.dir / "active")
    assert setup.find().python == str(active)


def test_a_missing_activated_environment_is_named_and_the_search_goes_on(
    setup: Setup,
) -> None:
    python = make_env(setup.root / ".venv")
    setup.environ["VIRTUAL_ENV"] = str(setup.dir / "gone")
    found = setup.find()
    assert found.python == str(python)
    assert "VIRTUAL_ENV names no environment" in found.describe()
