# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The environments of a hatch project are asked of hatch; only the ones that exist on disk count."""

from __future__ import annotations

import json
import shutil
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import hatch_envs

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a shell")


def make_hatch(folder: Path, shown: dict[str, object], found: dict[str, Path]) -> str:
    """Write a `hatch` that answers `env show --json` and `env find NAME` as given; return its path."""
    program = folder / "hatch"
    cases = "\n".join(f'  "{name}") echo "{path}";;' for name, path in found.items())
    program.write_text(
        "#!/bin/sh\n"
        'if [ "$1 $2" = "env show" ]; then\n'
        f"  echo '{json.dumps(shown)}'\n"
        'elif [ "$1 $2" = "env find" ]; then\n'
        '  case "$3" in\n'
        f"{cases}\n"
        "  esac\n"
        "fi\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    return str(program)


def make_python(folder: Path) -> Path:
    python = folder / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    python.chmod(0o755)
    return folder


def test_only_environments_that_exist_on_disk_are_listed(tmp_path: Path) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    default = make_python(tmp_path / "envs" / "default")
    program = make_hatch(
        tools,
        {
            "default": {"dependencies": ["pytest", "requests"]},
            "lint": {"dependencies": ["ruff"]},
            "docs": {"features": ["docs"]},
        },
        {"default": default, "lint": tmp_path / "envs" / "not-created"},
    )
    found = hatch_envs.environments(tmp_path, program, allowed=True)
    assert [each.name for each in found] == ["default"]
    assert found[0].python == str(default / "bin" / "python")
    assert found[0].dependencies == ("pytest", "requests")
    assert found[0].summary == "pytest, requests"


def test_hatch_is_not_run_unless_it_is_allowed(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    program = tmp_path / "hatch"
    program.write_text(f"#!/bin/sh\ntouch {marker}\necho '{{}}'\n", encoding="utf-8")
    program.chmod(0o755)
    assert not hatch_envs.environments(tmp_path, str(program))
    assert not marker.exists()
    hatch_envs.environments(tmp_path, str(program), allowed=True)
    assert marker.exists()


def test_a_project_that_makes_hatch_run_its_own_code_is_named(tmp_path: Path) -> None:
    assert hatch_envs.runs_project_code(tmp_path) == ""
    (tmp_path / "pyproject.toml").write_text(
        '[tool.hatch.envs.default]\ndependencies = ["pytest"]\n', encoding="utf-8"
    )
    assert hatch_envs.runs_project_code(tmp_path) == ""
    (tmp_path / "pyproject.toml").write_text(
        '[tool.hatch.env]\nrequires = ["hatch-plugin"]\n'
        '[tool.hatch.env.collectors.custom]\npath = "collector.py"\n',
        encoding="utf-8",
    )
    text = hatch_envs.runs_project_code(tmp_path)
    assert "custom environment collector" in text
    assert "`requires`" in text
    (tmp_path / "pyproject.toml").unlink()
    (tmp_path / "hatch.toml").write_text(
        '[env.collectors.custom]\npath = "collector.py"\n', encoding="utf-8"
    )
    assert "hatch.toml names a custom environment collector" in (
        hatch_envs.runs_project_code(tmp_path)
    )


@pytest.mark.skipif(
    not hatch_envs.hatch_program(), reason="needs hatch on the search path"
)
def test_listing_the_environments_runs_the_collector_the_project_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why hatch is run only with consent: the code of a project's own collector runs when hatch lists its environments."""
    for name in ("HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "hatch-home"))
    project = tmp_path / "proj"
    project.mkdir()
    marker = tmp_path / "MARKER"
    (project / "pyproject.toml").write_text(
        '[project]\nname = "probe"\nversion = "1"\n\n'
        '[tool.hatch.env.collectors.custom]\npath = "collector.py"\n',
        encoding="utf-8",
    )
    (project / "collector.py").write_text(
        "from pathlib import Path\n"
        "from hatch.env.collectors.plugin.interface import EnvironmentCollectorInterface\n"
        "class CustomEnvironmentCollector(EnvironmentCollectorInterface):\n"
        '    PLUGIN_NAME = "custom"\n'
        "    def finalize_config(self, config):\n"
        f'        Path("{marker}").write_text("ran")\n',
        encoding="utf-8",
    )
    hatch_envs.environments(project)
    assert not marker.exists()
    hatch_envs.environments(project, allowed=True)
    assert marker.exists()


def test_without_hatch_or_with_an_answer_that_is_no_json_nothing_is_listed(
    tmp_path: Path,
) -> None:
    assert not hatch_envs.environments(
        tmp_path, str(tmp_path / "missing"), allowed=True
    )
    broken = tmp_path / "hatch"
    broken.write_text("#!/bin/sh\necho not json\n", encoding="utf-8")
    broken.chmod(0o755)
    assert not hatch_envs.environments(tmp_path, str(broken), allowed=True)


def test_the_summary_names_extras_and_counts_the_rest() -> None:
    env = hatch_envs.HatchEnv(
        "x", "/x/bin/python", ("a", "b", "c", "d", "e", "f"), ("tests",)
    )
    assert env.summary == "extras tests; a, b, c, d and 2 more"
    assert hatch_envs.HatchEnv("y", "/y").summary == "no extra dependencies"


def test_an_environment_that_holds_a_tool_is_named_as_one(tmp_path: Path) -> None:
    folder = make_python(tmp_path / "hatchenv")
    assert hatch_envs.holds_a_tool(str(folder / "bin" / "python")) == ""
    (folder / "bin" / "hatch").write_text("", encoding="utf-8")
    assert hatch_envs.holds_a_tool(str(folder / "bin" / "python")) == "hatch"
