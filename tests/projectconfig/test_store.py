# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The settings file of a project: writing, the layers, and the table of the write gate."""

from __future__ import annotations

import stat
import tomllib
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.projectconfig import store
from fachwerk_mcp.storage import toml_writer

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


def test_the_writer_round_trips_text_lists_booleans_and_tables() -> None:
    table = {
        "python": 'C:\\py "quoted"\n\t\u00e4\u00f6 \U0001f600 \x7f',
        "ignore": ["a/", "b c"],
        "flag": False,
        "limit": 3,
        "code_gate": {"mode": "strict", "chain": {"bandit": "off"}},
        "projects": {"/home/me/work/app": {"python": "/x"}},
    }
    assert tomllib.loads(toml_writer.dumps(table)) == table


def test_the_writer_refuses_a_value_it_cannot_write() -> None:
    with pytest.raises(toml_writer.UnsupportedValueError):
        toml_writer.dumps({"x": object()})


def test_a_setting_is_written_outside_the_project_with_mode_0600(
    dirs: Dirs,
    project: Path,
) -> None:
    file = store.SettingsFile(dirs.project_config(project))
    file.apply({("ignore",): ["build/"], ("code_gate", "mode"): "strict"})
    assert dirs.config in file.path.parents
    assert project not in file.path.parents
    assert stat.S_IMODE(file.path.stat().st_mode) == 0o600
    assert file.get(("code_gate", "mode")) == "strict"
    assert not list(project.glob("**/*.toml.tmp"))


def test_clearing_a_key_removes_it_and_an_empty_table(
    dirs: Dirs,
    project: Path,
) -> None:
    file = store.SettingsFile(dirs.project_config(project))
    file.apply({("code_gate", "mode"): "strict", ("ignore",): ["x/"]})
    file.apply({("code_gate", "mode"): None})
    assert file.read() == {"ignore": ["x/"]}
    file.apply({("ignore",): None})
    assert file.read() == {}


def test_other_content_of_the_file_is_kept(dirs: Dirs, project: Path) -> None:
    path = dirs.project_config(project)
    path.parent.mkdir(parents=True)
    path.write_text('read_only = true\n[code_gate]\nprofile = "project"\n')
    store.SettingsFile(path).apply({("code_gate", "mode"): "off"})
    assert store.SettingsFile(path).read() == {
        "read_only": True,
        "code_gate": {"profile": "project", "mode": "off"},
    }


def test_a_damaged_file_is_never_overwritten(dirs: Dirs, project: Path) -> None:
    path = dirs.project_config(project)
    path.parent.mkdir(parents=True)
    path.write_text("this is [ not toml")
    with pytest.raises(store.StoreError):
        store.SettingsFile(path).apply({("ignore",): ["x/"]})
    assert path.read_text() == "this is [ not toml"


def test_the_stamp_changes_with_the_file(dirs: Dirs, project: Path) -> None:
    path = dirs.project_config(project)
    assert store.stamp(path) is None
    store.SettingsFile(path).apply({("ignore",): ["a/"]})
    first = store.stamp(path)
    store.SettingsFile(path).apply({("ignore",): ["a/", "b/"]})
    assert first is not None
    assert store.stamp(path) != first


def test_the_layers_separate_user_pyproject_and_requests(
    dirs: Dirs,
    project: Path,
) -> None:
    (project / "pyproject.toml").write_text(
        '[project]\nname = "demo"\n[tool.fachwerk-mcp]\nignore = ["gen/"]\n'
        'gate_mode = "off"\ntest_command = "make test"\nprotected = ["*.pem"]\n',
    )
    store.SettingsFile(dirs.project_config(project)).apply({("ignore",): ["mine/"]})
    layers = store.layers(project, dirs)
    assert layers.user == {"ignore": ["mine/"]}
    assert layers.pyproject == {"ignore": ["gen/"], "protected": ["*.pem"]}
    # what could start a program or check less is only a request
    assert layers.requests == {"gate_mode": "off", "test_command": "make test"}


def test_a_wrong_value_in_pyproject_is_named_and_left_out(
    dirs: Dirs,
    project: Path,
) -> None:
    (project / "pyproject.toml").write_text(
        '[tool.fachwerk-mcp]\nignore = ["/etc"]\n',
    )
    layers = store.layers(project, dirs)
    assert not layers.pyproject
    assert layers.problems


def test_the_table_of_the_user_in_the_global_file_is_a_user_layer(
    dirs: Dirs,
    project: Path,
) -> None:
    dirs.config.mkdir(parents=True)
    dirs.config_file.write_text(f'[projects."{project}"]\nignore = ["from-global/"]\n')
    assert store.layers(project, dirs).user == {"ignore": ["from-global/"]}


def test_the_gate_table_is_the_global_table_with_the_project_keys_on_top(
    dirs: Dirs,
    project: Path,
) -> None:
    dirs.config.mkdir(parents=True)
    dirs.config_file.write_text('[code_gate]\nmode = "strict"\nchosen = true\n')
    store.SettingsFile(dirs.project_config(project)).apply(
        {("code_gate", "mode"): "off"},
    )
    own = store.project_gate_overrides(dirs, project)
    assert own == {"mode": "off"}
    assert store.gate_table(dirs, own) == {"mode": "off", "chosen": True}
    assert store.gate_sources(dirs, project) == {
        "mode": "settings file of the project",
        "chosen": "configuration file",
    }
