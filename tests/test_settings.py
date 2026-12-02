# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Settings and directories."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp import settings
from fachwerk_mcp.settings import Settings, SettingsError
from fachwerk_mcp.storage.dirs import Dirs

if TYPE_CHECKING:
    from pathlib import Path


def test_defaults_need_no_setup_edits_and_commands_included() -> None:
    default = Settings()
    assert default.level == "run"  # edits via the write gate, commands in a sandbox
    assert default.host == "127.0.0.1"
    assert not default.roots


def test_unknown_level_is_refused() -> None:
    with pytest.raises(SettingsError, match="unknown access level"):
        Settings(level="root")


def test_bad_port_is_refused() -> None:
    with pytest.raises(SettingsError, match="port"):
        Settings(port=70000)


def test_missing_file_means_defaults(tmp_path: Path) -> None:
    assert settings.load(tmp_path / "none.toml") == Settings()


def test_file_is_read_and_relative_roots_follow_the_file(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    config = tmp_path / "config.toml"
    config.write_text('roots = ["repo"]\nlevel = "write"\nport = 9000\n')
    loaded = settings.load(config)
    assert loaded.roots == ((tmp_path / "repo").resolve(),)
    assert (loaded.level, loaded.port) == ("write", 9000)


def test_unknown_key_is_an_error_not_silently_ignored(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text("levle = 1\n")
    with pytest.raises(SettingsError, match="levle"):
        settings.load(config)


def test_broken_toml_names_the_file(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text("roots = [\n")
    with pytest.raises(SettingsError, match=r"config\.toml"):
        settings.load(config)


def test_overrides_skip_none() -> None:
    assert (
        Settings(level="write").with_overrides(level=None, port=1234).level == "write"
    )


def test_dirs_follow_xdg_and_ignore_relative_values(tmp_path: Path) -> None:
    dirs = Dirs.from_environment(
        {"XDG_CONFIG_HOME": str(tmp_path / "c"), "XDG_STATE_HOME": "relative/path"},
        home=tmp_path / "home",
    )
    assert dirs.config == tmp_path / "c" / "fachwerk-mcp"
    assert dirs.state == tmp_path / "home" / ".local" / "state" / "fachwerk-mcp"
    assert dirs.cache == tmp_path / "home" / ".cache" / "fachwerk-mcp"


def test_project_cache_is_stable_per_root_and_outside_it(
    dirs: Dirs, tmp_path: Path
) -> None:
    root = tmp_path / "p"
    root.mkdir()
    assert dirs.project_cache(root) == dirs.project_cache(root)
    assert dirs.project_cache(root) != dirs.project_cache(tmp_path)
    assert root not in dirs.project_cache(root).parents


def test_project_state_and_config_are_per_root_and_outside_it(
    dirs: Dirs, tmp_path: Path
) -> None:
    root = tmp_path / "p"
    root.mkdir()
    assert dirs.project_state(root) == dirs.project_state(root)
    assert dirs.project_state(root) != dirs.project_state(tmp_path)
    assert dirs.project_config(root).suffix == ".toml"
    assert root not in dirs.project_state(root).parents
    assert root not in dirs.project_config(root).parents


def test_the_tools_by_line_number_are_off_by_default_and_a_switch_of_the_file(
    tmp_path: Path,
) -> None:
    assert not Settings().line_tools
    config = tmp_path / "config.toml"
    config.write_text("line_tools = true\n")
    assert settings.load(config).line_tools


def test_line_tools_must_be_true_or_false(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('line_tools = "yes"\n')
    with pytest.raises(SettingsError, match="line_tools"):
        settings.load(config)


@pytest.mark.parametrize("table", ["projects", "sandbox", "lsp", "code_gate"])
def test_the_tables_other_modules_read_are_not_unknown_settings(
    tmp_path: Path, table: str
) -> None:
    config = tmp_path / "config.toml"
    config.write_text(f"[{table}]\n")
    assert settings.load(config) == Settings()


def test_a_misspelled_top_level_key_is_still_refused(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text("projcts = 1\n")
    with pytest.raises(SettingsError, match="projcts"):
        settings.load(config)
