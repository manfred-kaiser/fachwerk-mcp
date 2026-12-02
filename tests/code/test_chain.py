# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The chain of a project: detection from dependencies and check scripts, the file-area mapping, the settings and the summary of what the gate would do."""

from __future__ import annotations

import importlib.util
import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import chain, chain_adapters, recommended
from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.gate_profile import chain_lines, profile_summary
from fachwerk_mcp.code.project_settings import GateSettings, proposal_problems
from tests.code.gate_support import NEEDS_CHAIN

if TYPE_CHECKING:
    from pathlib import Path


PYPROJECT = """\
[project]
name = "demo"
requires-python = ">=3.11"
dependencies = ["requests"]

[project.optional-dependencies]
lint = ["bandit[toml]>=1.7", "pylint", "pyright"]

[tool.hatch.envs.lint.scripts]
check = [
  "black --check src tests",
  "bandit -c pyproject.toml -r src",
  "bandit -c pyproject.toml -s B101,B404 -r tests",
  "mypy --strict src",
]
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    (root / "src" / "demo").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (root / "src" / "demo" / "__init__.py").write_text(
        '"""Demo."""\n', encoding="utf-8"
    )
    return root


# -- detection ------------------------------------------------------------------------------------------------------


def test_tools_are_found_in_dependencies_and_scripts(project: Path) -> None:
    found = chain.detect(project)
    assert {"bandit", "pylint", "black", "mypy"} <= set(found.named)
    assert (
        "pyproject.toml [project.optional-dependencies.lint]" in found.named["bandit"]
    )


def test_a_linter_the_gate_does_not_run_is_named_as_unsupported(project: Path) -> None:
    assert "pyright" in chain.detect(project).unsupported


def test_the_command_of_a_file_area_is_the_one_with_the_closest_path(
    project: Path,
) -> None:
    found = chain.detect(project)
    tests = found.command_for("bandit", "tests/test_a.py", project)
    source = found.command_for("bandit", "src/demo/a.py", project)
    assert tests is not None
    assert source is not None
    assert "B101,B404" in tests.options
    assert "B101,B404" not in source.options


def test_a_command_line_is_split_into_options_and_paths() -> None:
    command = chain.parse_command(
        "bandit -c pyproject.toml -s B101 -r src tests", "script"
    )[0]
    assert command.paths == ("src", "tests")
    assert "-s" in command.options
    assert "B101" in command.options


def test_tox_and_pre_commit_are_read(tmp_path: Path) -> None:
    (tmp_path / "tox.ini").write_text(
        "[testenv:lint]\ndeps = flake8\ncommands = flake8 src\n", encoding="utf-8"
    )
    (tmp_path / ".pre-commit-config.yaml").write_text(
        "repos:\n- repo: x\n  hooks:\n  - id: bandit\n    args: ['-s', 'B101']\n",
        encoding="utf-8",
    )
    found = chain.detect(tmp_path)
    assert {"flake8", "bandit"} <= set(found.named)
    assert found.commands["bandit"][0].options == ("-s", "B101")


def test_an_empty_folder_names_nothing(tmp_path: Path) -> None:
    found = chain.detect(tmp_path)
    assert (found.named, found.commands, found.unsupported) == ({}, {}, {})


# -- the recommended policy -----------------------------------------------------------------------------------------


def test_the_recommended_files_are_rendered_per_area_into_the_cache_folder(
    project: Path, tmp_path: Path
) -> None:
    facts = recommended.detect_facts(project, {})
    cache = tmp_path / "cache"
    source = recommended.render(project, facts, "src", cache)
    tests = recommended.render(project, facts, "tests", cache)
    assert "B101" not in source["bandit"].read_text(encoding="utf-8")
    assert "B101" in tests["bandit"].read_text(encoding="utf-8")
    assert all(
        path.is_relative_to(cache) for path in [*source.values(), *tests.values()]
    )
    assert sorted(p.name for p in project.rglob("*") if p.is_file()) == [
        "__init__.py",
        "pyproject.toml",
    ], "nothing is written into the project"


def test_the_area_of_a_file_follows_the_policy() -> None:
    assert recommended.area_of("tests/test_a.py") == "tests"
    assert recommended.area_of("pkg/conftest.py") == "tests"
    assert recommended.area_of("src/demo/a.py") == "src"


# -- settings -------------------------------------------------------------------------------------------------------


def test_the_default_profile_is_recommended_and_not_yet_chosen() -> None:
    settings = GateSettings.from_table({})
    assert (settings.profile, settings.chosen, settings.missing_tool) == (
        "recommended",
        False,
        "block",
    )


def test_the_keys_that_weaken_the_gate_are_user_only() -> None:
    for key in ("profile", "chosen", "chain", "missing_tool", "pylint"):
        assert proposal_problems({"code_gate": {key: "project"}}), key
    assert not proposal_problems({"code_gate": {"mode": "strict"}})


def test_a_custom_profile_sets_each_tool() -> None:
    settings = GateSettings.from_table(
        {
            "profile": "custom",
            "chain": {"bandit": "off", "pylint": "project", "flake8": True},
        }
    )
    assert settings.chain == {
        "bandit": "off",
        "pylint": "project",
        "flake8": "recommended",
    }
    assert GateSettings.from_table({"chain": {"nonsense": "off"}}).problems


# -- the summary and the report line --------------------------------------------------------------------------------


def test_the_summary_says_what_a_tool_is_set_to(project: Path) -> None:
    summary = profile_summary(
        project, {"profile": "custom", "chosen": True, "chain": {"bandit": "off"}}
    )
    assert summary.state_of("bandit").state == "off"
    assert "off by user choice" in summary.state_of("bandit").label
    assert any("pyright" in line for line in summary.lines())


def test_the_summary_for_recommended_lists_the_ignored_policy_of_the_project(
    project: Path,
) -> None:
    (project / "pyproject.toml").write_text(
        PYPROJECT + '\n[tool.ruff.lint]\nignore = ["D", "ANN401"]\n', encoding="utf-8"
    )
    lines = profile_summary(project, {"profile": "recommended", "chosen": True}).lines()
    assert any(line.startswith("- ruff ignores") and "ANN401" in line for line in lines)
    assert "only the recommended chain is what we test and measure" in lines[-1].lower()


def test_the_report_line_appears_only_when_something_differs(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "pyproject.toml").write_text('[project]\nname = "p"\n', encoding="utf-8")
    gate = CodeGate.from_config(
        plain, sys.executable, None, cache_dir=tmp_path / "cache"
    )
    assert not chain_lines(gate.plan)
    other = CodeGate.from_config(
        plain,
        sys.executable,
        None,
        overrides={"profile": "project"},
        cache_dir=tmp_path / "cache",
    )
    [line] = chain_lines(other.plan)
    assert "profile project" in line
    assert "we test and measure" in line


# -- fail closed ----------------------------------------------------------------------------------------------------

CLEAN = '"""Demo."""\n\n\ndef first() -> int:\n    """Return one."""\n    return 1\n'


def failing_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kw: object) -> str:
        return "the tool crashed"

    monkeypatch.setattr(chain_adapters.ChainAdapter, "_execute", boom)


@NEEDS_CHAIN
def test_a_tool_that_cannot_run_blocks_the_write_and_is_named(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = CodeGate.from_config(
        project, sys.executable, None, cache_dir=tmp_path / "cache"
    )
    gate.adapters = [a for a in gate.adapters if a.name == "bandit"]
    failing_tool(monkeypatch)
    verdict = gate.check("src/demo/a.py", "", CLEAN)
    assert "bandit" in verdict.blocked
    assert "not available" in verdict.blocked
    assert "missing_tool" in verdict.blocked


@NEEDS_CHAIN
def test_missing_tool_warn_makes_it_a_notice(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = CodeGate.from_config(
        project,
        sys.executable,
        None,
        overrides={"missing_tool": "warn"},
        cache_dir=tmp_path / "cache",
    )
    gate.adapters = [a for a in gate.adapters if a.name == "bandit"]
    failing_tool(monkeypatch)
    verdict = gate.check("src/demo/a.py", "", CLEAN)
    assert verdict.blocked == ""
    assert any("bandit" in note for note in [*verdict.notices, *verdict.skipped])


@NEEDS_CHAIN
def test_the_report_names_the_tools_that_ran(project: Path, tmp_path: Path) -> None:
    gate = CodeGate.from_config(
        project, sys.executable, None, cache_dir=tmp_path / "cache"
    )
    gate.adapters = [a for a in gate.adapters if a.name in {"bandit", "flake8"}]
    verdict = gate.check("src/demo/a.py", "", CLEAN)
    assert verdict.blocked == ""
    assert {"bandit", "flake8"} <= set(verdict.tools)
    assert "bandit" in verdict.report()


# -- a conflict between two tools -----------------------------------------------------------------------------------

REFLOWED = (
    '"""Demo."""\n\nimport subprocess  # nosec B404\n\n\ndef run(command: list[str]) -> int:\n    """Run a fixed command."""\n'
    '    return subprocess.run(["git", "--version", "--build-options", command[0]], check=False).returncode  # noqa: S603  # nosec B603 B607\n'
)


@NEEDS_CHAIN
@pytest.mark.skipif(importlib.util.find_spec("black") is None, reason="black is needed")
def test_a_finding_that_the_formatter_brings_in_is_named_as_a_conflict(
    project: Path, tmp_path: Path
) -> None:
    gate = CodeGate.from_config(
        project, sys.executable, None, cache_dir=tmp_path / "cache"
    )
    gate.adapters = [a for a in gate.adapters if a.name in {"black_api", "ruff_cli"}]
    verdict = gate.check("src/demo/a.py", "", REFLOWED)
    assert "Conflict between tools" in verdict.blocked
    assert verdict.conflicts
