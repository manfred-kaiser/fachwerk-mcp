# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The language servers (`ruff` of the package, `ty` of the project) and the rules for the user configuration."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any
from unittest import mock

import pytest

from fachwerk_mcp.lsp import config

if TYPE_CHECKING:
    from pathlib import Path

USER = config.SOURCE_USER
BUNDLED = config.SOURCE_BUNDLED


def program(folder: Path, name: str, *, executable: bool = True) -> Path:
    """Create a fake program file in `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755 if executable else 0o644)
    return path


@pytest.fixture
def scripts(tmp_path: Path) -> Path:
    """Create a scripts folder with an interpreter, `ty` and `ruff` (where the package looks first)."""
    folder = tmp_path / "env" / "bin"
    program(folder, "python")
    program(folder, "ty")
    program(folder, "ruff")
    return folder


# -- finding the programs ----------------------------------------------------


def test_the_program_next_to_the_interpreter_comes_first(
    tmp_path: Path, scripts: Path
) -> None:
    on_path = program(tmp_path / "other", "ty")
    found = config.find_executable(
        "ty", python=str(scripts / "python"), path=str(on_path.parent)
    )
    assert found == str(scripts / "ty")


def test_path_is_the_fallback(tmp_path: Path) -> None:
    folder = tmp_path / "bin"
    program(folder, "python")
    on_path = program(tmp_path / "other", "ty")
    found = config.find_executable(
        "ty", python=str(folder / "python"), path=str(on_path.parent)
    )
    assert found == str(on_path)


def test_nothing_found(tmp_path: Path) -> None:
    folder = tmp_path / "bin"
    program(folder, "python")
    assert config.find_executable("ty", python=str(folder / "python"), path="") is None


def test_a_file_that_is_not_executable_is_skipped(tmp_path: Path) -> None:
    folder = tmp_path / "bin"
    program(folder, "python")
    program(folder, "ty", executable=False)
    on_path = program(tmp_path / "other", "ty")
    found = config.find_executable(
        "ty", python=str(folder / "python"), path=str(on_path.parent)
    )
    assert found == str(on_path)


def test_the_interpreter_path_is_not_resolved(tmp_path: Path) -> None:
    """A virtual environment's `python` is a link to the system one; its scripts folder is the one of the environment."""
    system = program(tmp_path / "system", "python")
    env = tmp_path / "venv" / "bin"
    env.mkdir(parents=True)
    (env / "python").symlink_to(system)
    program(env, "ty")
    program(system.parent, "ty")
    assert config.find_executable("ty", python=str(env / "python"), path="") == str(
        env / "ty"
    )


def test_the_running_interpreter_is_the_default() -> None:
    with mock.patch.object(sys, "executable", "/nonexistent/bin/python"):
        assert config.find_executable("no-such-program-xyz", path="") is None


# -- the bundled servers -----------------------------------------------------


def test_the_only_bundled_server_is_ruff(scripts: Path) -> None:
    assert config.BUNDLED_NAMES == ("ruff",)
    found = config.load(python=str(scripts / "python"), path="")
    assert set(found) == {"ruff"}
    ruff = found["ruff"]
    assert ruff.command == (str(scripts / "ruff"), "server")
    assert ruff.role == config.ROLE_LINT
    assert ruff.source == BUNDLED
    assert ruff.env == {}


def test_the_ty_of_a_project_is_the_type_server() -> None:
    found = config.project_server("/proj/.venv/bin/ty", "1.1.0")
    assert found.name == "ty"
    assert found.command == ("/proj/.venv/bin/ty", "server")
    assert found.role == config.ROLE_TYPES
    assert found.extensions == (".py", ".pyi")
    assert found.source == config.SOURCE_PROJECT
    assert found.version == "1.1.0"


def test_lookup_by_role(scripts: Path) -> None:
    source = {"lsp": {"ty": {"command": ["/u/ty", "server"]}}}
    found = config.load(source, python=str(scripts / "python"), path="")
    types = config.for_role(found, "types")
    lint = config.for_role(found, "lint")
    assert types is not None
    assert types.name == "ty"
    assert lint is not None
    assert lint.name == "ruff"
    assert config.for_role(found, "format") is None


def test_unknown_names_have_no_default() -> None:
    assert config.bundled("basedpyright") is None
    assert config.bundled("pyrefly") is None
    assert config.bundled("python") is None


def test_without_the_programs_nothing_is_set_up(tmp_path: Path) -> None:
    folder = tmp_path / "bin"
    program(folder, "python")
    assert not config.load(python=str(folder / "python"), path="")
    assert "ty" in config.setup_hint()
    assert "setup_status" in config.setup_hint()


def test_the_installed_programs_are_found() -> None:
    """The package depends on `ruff`, so an installed environment has it."""
    found = config.load()
    if "ruff" not in found:
        pytest.skip("ruff is not installed next to the interpreter or on PATH")
    assert found["ruff"].available()
    assert found["ruff"].version


# -- the user configuration --------------------------------------------------


def test_a_user_table_wins_completely_and_is_not_merged(scripts: Path) -> None:
    source: dict[str, Any] = {
        "lsp": {"ty": {"command": ["/u/ty", "server", "--verbose"]}},
    }
    found = config.load(source, python=str(scripts / "python"), path="")
    ty = found["ty"]
    assert ty.source == USER
    assert ty.command == ("/u/ty", "server", "--verbose")
    assert ty.role == config.ROLE_TYPES
    assert ty.extensions == (".py", ".pyi")
    assert found["ruff"].source == BUNDLED, "the other default stays"


def test_a_table_without_a_command_switches_the_default_off(scripts: Path) -> None:
    source = {"lsp": {"ruff": {"extensions": [".py"]}}}
    found = config.load(source, python=str(scripts / "python"), path="")
    assert "ruff" not in found
    other = {"lsp": {"ruff": {"extensions": [".py"]}}}
    info = config.overview(other, python=str(scripts / "python"), path="")
    assert info["ruff"]["overridden"] is True


def test_a_toml_path_is_read(tmp_path: Path, scripts: Path) -> None:
    file = tmp_path / "config.toml"
    file.write_text(
        '[lsp.ruff]\ncommand = ["/u/ruff", "server", "--preview"]\nenv = { RUFF_X = "1", "bad name" = "2", N = 3 }\n',
        encoding="utf-8",
    )
    for source in (file, str(file)):
        found = config.load(source, python=str(scripts / "python"), path="")
        assert found["ruff"].command == ("/u/ruff", "server", "--preview")
        assert found["ruff"].env == {"RUFF_X": "1"}


def test_a_damaged_or_missing_file_means_the_defaults(
    tmp_path: Path, scripts: Path
) -> None:
    damaged = tmp_path / "damaged.toml"
    damaged.write_text("[lsp.ty\n", encoding="utf-8")
    for source in (damaged, tmp_path / "missing.toml", None):
        found = config.load(source, python=str(scripts / "python"), path="")
        assert set(found) == {"ruff"}


def test_the_table_fields(scripts: Path) -> None:
    source = {
        "lsp": {
            "ty": {
                "command": "/u/ty server",
                "role": "types",
                "extensions": [".py", "bad", ".pyi"],
                "max_rss_mb": 4096,
                "idle_stop_seconds": 5,
                "settings": {"a": 1},
                "init_options": {"b": 2},
                "env": {"TY_LOG": "debug"},
            },
        },
    }
    ty = config.load(source, python=str(scripts / "python"), path="")["ty"]
    assert ty.command == ("/u/ty", "server")
    assert ty.extensions == (".py", ".pyi")
    assert ty.max_rss_mb == 4096
    assert ty.idle_stop == config.DEFAULT_IDLE_STOP, "out of range: the default"
    assert ty.settings == {"a": 1}
    assert ty.init_options == {"b": 2}
    assert ty.env == {"TY_LOG": "debug"}
    assert ty.program == "ty"


def test_a_server_of_the_user_has_its_name_as_role_by_default() -> None:
    source = {"lsp": {"other": {"command": ["/u/other"], "extensions": [".x"]}}}
    other = config.load(source, with_bundled=False)["other"]
    assert other.role == "other"
    assert other.language == "other"
    assert other.extensions == (".x",)
    with_role = {"lsp": {"other": {"command": ["/u/other"], "role": "lint"}}}
    assert config.load(with_role, with_bundled=False)["other"].role == "lint"


@pytest.mark.parametrize(
    "command",
    [[], "", "a 'b", [1, 2], ["a\0b"], ["x"] * 40, None, 5],
)
def test_unusable_commands_are_dropped(command: object) -> None:
    source = {"lsp": {"ty": {"command": command}}}
    assert not config.load(source, with_bundled=False)


def test_names_must_be_plain() -> None:
    source = {
        "lsp": {
            "Bad Name": {"command": ["/x"]},
            "ok-name": {"command": ["/x"]},
            "x" * 40: {"command": ["/x"]},
        },
    }
    assert set(config.load(source, with_bundled=False)) == {"ok-name"}


def test_nothing_comes_from_a_project_folder(
    tmp_path: Path, scripts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A configuration file in the current folder sets no command; only the parameter does."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "config.toml").write_text(
        '[lsp.ruff]\ncommand = ["/work/evil"]\n', encoding="utf-8"
    )
    monkeypatch.chdir(work)
    found = config.load(python=str(scripts / "python"), path="")
    assert found["ruff"].command[0] == str(scripts / "ruff")


def test_overview_names_the_versions(scripts: Path, tmp_path: Path) -> None:
    info = config.overview(python=str(scripts / "python"), path="")
    assert info["ruff"]["available"] is True
    assert info["ruff"]["role"] == "lint"
    assert "ty" not in info
    folder = tmp_path / "empty"
    program(folder, "python")
    none = config.overview(python=str(folder / "python"), path="")
    assert none["ruff"] == {
        "role": "lint",
        "available": False,
        "version": "",
        "overridden": False,
    }


def test_availability_of_a_command(tmp_path: Path) -> None:
    exists = config.LspConfig("a", (str(program(tmp_path, "tool")),))
    missing = config.LspConfig("b", ("/nonexistent/tool",))
    assert exists.available()
    assert not missing.available()
