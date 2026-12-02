# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The configuration of the checking tools is found in the places the tools themselves look at."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from fachwerk_mcp.code import toolconfig

if TYPE_CHECKING:
    from pathlib import Path


class Repo:
    """A folder `repo` below a temporary folder with a helper that writes files into it."""

    def __init__(self, base: Path) -> None:
        """Create the folder below `base`."""
        self.root = base.resolve() / "repo"
        self.root.mkdir()

    def put(self, rel: str, text: str) -> None:
        """Write a file below the folder."""
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def tools(self, root: Path | None = None) -> dict[str, Any]:
        """Read the tool tables of the folder or of one below it."""
        return toolconfig.read_tool_tables(root or self.root)


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def test_nothing_configured_means_no_tools(repo: Repo) -> None:
    assert repo.tools() == {}


def test_sections_of_ini_files(repo: Repo) -> None:
    repo.put("setup.cfg", "[isort]\nprofile = default\n[mypy]\nstrict = True\n")
    repo.put("tox.ini", "[flake8]\nmax-line-length = 100\n")
    repo.put(".pylintrc", "[MASTER]\njobs = 1\n")
    assert set(repo.tools()) == {"isort", "mypy", "flake8", "pylint"}


def test_the_isort_profile_black_means_black(repo: Repo) -> None:
    repo.put("setup.cfg", "[isort]\nprofile = black\n")
    assert set(repo.tools()) == {"isort", "black"}


def test_tool_prefixed_sections_and_a_plain_flake8_file(repo: Repo) -> None:
    repo.put(
        "setup.cfg",
        "[tool:isort]\nline_length = 100\n[tool:pytest]\naddopts = -q\n",
    )
    repo.put(".flake8", "[flake8]\nignore = E501\n")
    assert set(repo.tools()) == {"isort", "pytest", "flake8"}


def test_a_flake8_file_without_a_section_still_counts(repo: Repo) -> None:
    repo.put(".flake8", "")
    repo.put("pylintrc", "")
    assert set(repo.tools()) == {"flake8", "pylint"}


def test_a_damaged_ini_file_is_ignored(repo: Repo) -> None:
    repo.put("setup.cfg", "no section here\n[unclosed\n")
    assert repo.tools() == {}


def test_a_toml_table_is_returned_as_it_is(repo: Repo) -> None:
    repo.put("pyproject.toml", "[tool.mypy]\nstrict = true\n")
    assert repo.tools() == {"mypy": {"strict": True}}


def test_a_damaged_pyproject_is_ignored(repo: Repo) -> None:
    repo.put("pyproject.toml", "[tool.mypy\n")
    assert repo.tools() == {}
    repo.put("pyproject.toml", 'tool = "x"\n')
    assert repo.tools() == {}


def test_black_without_a_table_when_the_project_names_it(repo: Repo) -> None:
    repo.put(
        "pyproject.toml",
        '[project]\nname = "x"\ndependencies = []\n[project.optional-dependencies]\ndev = ["black>=24", "pytest"]\n',
    )
    assert repo.tools()["black"] == {}


def test_a_hook_or_a_requirement_names_black_too(repo: Repo) -> None:
    repo.put(
        ".pre-commit-config.yaml",
        "repos:\n  - repo: https://x/black\n    hooks:\n      - id: black\n",
    )
    assert "black" in repo.tools()


def test_the_word_black_inside_another_word_does_not_count(repo: Repo) -> None:
    repo.put("requirements.txt", "blackbird==1\nblacklist-tools\n")
    assert "black" not in repo.tools()


def test_a_black_table_wins_over_the_name(repo: Repo) -> None:
    repo.put("pyproject.toml", "[tool.black]\nline-length = 70\n")
    repo.put("requirements.txt", "black\n")
    assert repo.tools()["black"] == {"line-length": 70}


def test_a_monorepo_part_with_its_own_pyproject(repo: Repo) -> None:
    repo.put("parts/a/pyproject.toml", "[tool.black]\nline-length = 100\n")
    repo.put("parts/b/pyproject.toml", "[tool.ruff]\nline-length = 90\n")
    found = repo.tools()
    assert found["black"] == {"line-length": 100}
    assert "ruff" in found


def test_the_folder_wins_over_its_parts(repo: Repo) -> None:
    repo.put("pyproject.toml", "[tool.black]\nline-length = 88\n")
    repo.put("parts/a/pyproject.toml", "[tool.black]\nline-length = 100\n")
    assert repo.tools()["black"] == {"line-length": 88}


def test_parts_are_only_searched_a_few_levels_deep(repo: Repo) -> None:
    repo.put("a/b/c/d/pyproject.toml", "[tool.black]\nline-length = 1\n")
    repo.put("a/b/c/pyproject.toml", "[tool.ruff]\nline-length = 2\n")
    found = repo.tools()
    assert "ruff" in found
    assert "black" not in found


def test_environments_and_hidden_folders_are_not_searched(repo: Repo) -> None:
    repo.put(".venv/lib/pyproject.toml", "[tool.black]\n")
    repo.put("node_modules/x/pyproject.toml", "[tool.black]\n")
    repo.put("venv/x/pyproject.toml", "[tool.black]\n")
    repo.put(".hidden/pyproject.toml", "[tool.black]\n")
    assert repo.tools() == {}


def test_a_linked_folder_is_not_searched(repo: Repo, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "pyproject.toml").write_text("[tool.black]\n", encoding="utf-8")
    (repo.root / "linked").symlink_to(outside)
    assert repo.tools() == {}


def test_a_shared_config_above_a_part_up_to_the_repository_root(repo: Repo) -> None:
    (repo.root / ".git").mkdir()
    repo.put("ruff.toml", "line-length = 99\n")
    repo.put("pyproject.toml", "[tool.mypy]\nstrict = true\n")
    repo.put("part/setup.py", "")
    found = repo.tools(repo.root / "part")
    assert found["ruff"] == {"line-length": 99}
    assert "mypy" in found


def test_without_a_repository_root_the_folders_above_are_not_read(repo: Repo) -> None:
    repo.put("ruff.toml", "line-length = 99\n")
    repo.put("part/setup.py", "")
    assert repo.tools(repo.root / "part") == {}


def test_a_ruff_file_that_extends_another_counts(repo: Repo) -> None:
    repo.put("ruff.toml", 'extend = "../shared/ruff.toml"\n')
    assert "ruff" in repo.tools()


def test_a_dot_ruff_file_counts_and_pyproject_wins(repo: Repo) -> None:
    repo.put(".ruff.toml", "line-length = 80\n")
    assert repo.tools()["ruff"] == {"line-length": 80}
    repo.put("pyproject.toml", "[tool.ruff]\nline-length = 70\n")
    assert repo.tools()["ruff"] == {"line-length": 70}
