# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Settings per project: the global file, the project file and how the two are layered."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import project_settings
from fachwerk_mcp.code.project_settings import ProjectSettings

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "app"
    folder.mkdir()
    return folder


@pytest.fixture
def config(tmp_path: Path) -> Path:
    return tmp_path / "config.toml"


def test_no_file_and_no_entry_mean_the_defaults(root: Path, config: Path) -> None:
    assert project_settings.load(root) == ProjectSettings()
    assert project_settings.load(root, config) == ProjectSettings()
    config.write_text('[projects."/elsewhere"]\nread_only = true\n', encoding="utf-8")
    assert not project_settings.load(root, config).read_only


def test_the_entry_of_the_project_is_read(root: Path, config: Path) -> None:
    config.write_text(
        f'[projects."{root}"]\npython = "/p/bin/python"\nignore = ["build/", "*.gen.py"]\n'
        'read_only = true\nprofile = "plan"\nexclude_tools = ["delete_file"]\n'
        f'[projects."{root}".code_gate]\nmissing_tool = "warn"\n',
        encoding="utf-8",
    )
    found = project_settings.load(root, config)
    assert found.python == "/p/bin/python"
    assert found.ignore == ("build/", "*.gen.py")
    assert found.read_only
    assert found.profile == "plan"
    assert found.exclude_tools == frozenset({"delete_file"})
    assert found.code_gate == {"missing_tool": "warn"}
    assert not found.problems


def test_wrong_entries_are_left_out_and_named(root: Path, config: Path) -> None:
    config.write_text(
        f'[projects."{root}"]\nread_only = "yes"\nignore = 3\nwhat = 1\n',
        encoding="utf-8",
    )
    found = project_settings.load(root, config)
    assert not found.read_only
    assert not found.ignore
    assert len(found.problems) == 3
    assert any("what: unknown setting" in problem for problem in found.problems)


def test_the_removed_test_command_is_named_as_unknown_not_applied(
    root: Path, config: Path
) -> None:
    config.write_text(
        f'[projects."{root}"]\ntest_command = "make test"\nprotect_git = false\n',
        encoding="utf-8",
    )
    found = project_settings.load(root, config)
    assert found == ProjectSettings(problems=found.problems)
    assert any("test_command: unknown setting" in p for p in found.problems)
    assert any("protect_git: unknown setting" in p for p in found.problems)


def test_wrong_types_of_every_key_are_named() -> None:
    found = project_settings.parse(
        {
            "python": 1,
            "profile": [],
            "code_gate": "x",
            "exclude_tools": "x",
            "roots": [1],
        }
    )
    assert found == ProjectSettings(problems=found.problems)
    assert len(found.problems) == 5


def test_a_damaged_file_means_the_defaults(root: Path, config: Path) -> None:
    config.write_text("[projects\n", encoding="utf-8")
    assert project_settings.load(root, config) == ProjectSettings()


def test_projects_that_is_not_a_table_means_the_defaults(
    root: Path, config: Path
) -> None:
    config.write_text('projects = "x"\n', encoding="utf-8")
    assert project_settings.load(root, config) == ProjectSettings()
    config.write_text(f'[projects]\n"{root}" = 1\n', encoding="utf-8")
    assert project_settings.load(root, config) == ProjectSettings()


def test_the_entry_is_found_through_a_link_and_a_home_prefix(
    root: Path, config: Path, tmp_path: Path
) -> None:
    link = tmp_path / "link"
    link.symlink_to(root)
    config.write_text(f'[projects."{link}"]\nread_only = true\n', encoding="utf-8")
    assert project_settings.load(root, config).read_only


def test_python_and_roots_are_expanded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    found = project_settings.parse({"python": "~/bin/python", "roots": ["~/other"]})
    assert found.python == str(tmp_path / "bin" / "python")
    assert found.roots == (str(tmp_path / "other"),)


def test_lists_are_capped() -> None:
    found = project_settings.parse({"ignore": ["x"] * 500})
    assert len(found.ignore) == project_settings.MAX_LIST


def test_ignored_paths() -> None:
    found = project_settings.parse({"ignore": ["build/", "*.gen.py", "docs/old/x.py"]})
    assert found.ignored("build/a.py")
    assert found.ignored("pkg/build/a.py")
    assert found.ignored("pkg/models.gen.py")
    assert found.ignored("docs/old/x.py")
    assert not found.ignored("pkg/builder.py")
    assert not ProjectSettings().ignored("anything.py")


def test_the_project_file_alone_is_enough(root: Path, tmp_path: Path) -> None:
    own = tmp_path / "own.toml"
    own.write_text('read_only = true\nprofile = "read"\n', encoding="utf-8")
    found = project_settings.load(root, project_file=own)
    assert found.read_only
    assert found.profile == "read"


def test_the_project_file_overrides_the_global_file_key_by_key(
    root: Path, config: Path, tmp_path: Path
) -> None:
    config.write_text(
        f'[projects."{root}"]\nprofile = "edit"\nignore = ["build/"]\nread_only = true\n'
        f'[projects."{root}".code_gate]\nmode = "strict"\n',
        encoding="utf-8",
    )
    own = tmp_path / "own.toml"
    own.write_text(
        'profile = "plan"\nignore = ["dist/"]\n[code_gate]\nother = 1\n',
        encoding="utf-8",
    )
    found = project_settings.load(root, config, own)
    assert found.profile == "plan"
    assert found.ignore == ("dist/",)
    assert found.code_gate == {"other": 1}
    assert found.read_only  # not set in the project file: the global value stays


def test_a_missing_or_damaged_project_file_leaves_the_global_values(
    root: Path, config: Path, tmp_path: Path
) -> None:
    config.write_text(f'[projects."{root}"]\nread_only = true\n', encoding="utf-8")
    assert project_settings.load(root, config, tmp_path / "missing.toml").read_only
    broken = tmp_path / "broken.toml"
    broken.write_text("[x\n", encoding="utf-8")
    assert project_settings.load(root, config, broken).read_only


def test_the_project_file_cannot_carry_a_projects_table(
    root: Path, tmp_path: Path
) -> None:
    own = tmp_path / "own.toml"
    own.write_text(f'[projects."{root}"]\nread_only = true\n', encoding="utf-8")
    found = project_settings.load(root, project_file=own)
    assert not found.read_only
    assert found.problems == ("projects: unknown setting",)


def test_index_skip_adds_the_patterns_to_the_base(root: Path, config: Path) -> None:
    def base(rel: str) -> bool:
        return rel.endswith(".env")

    assert project_settings.index_skip(root, base, config) is base
    config.write_text(f'[projects."{root}"]\nignore = ["build/"]\n', encoding="utf-8")
    skip = project_settings.index_skip(root, base, config)
    assert skip("build/a.py")
    assert skip("x/.env")
    assert not skip("src/a.py")


def test_index_skip_reads_the_project_file(root: Path, tmp_path: Path) -> None:
    own = tmp_path / "own.toml"
    own.write_text('ignore = ["gen/"]\n', encoding="utf-8")
    skip = project_settings.index_skip(root, lambda _rel: False, project_file=own)
    assert skip("gen/a.py")
