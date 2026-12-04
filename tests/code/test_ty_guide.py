# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The first message and the instructions: what the server finds in a project, and the commands, the configuration and the decisions derived from it."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from fachwerk_mcp.code import ty_guide, ty_probe, ty_setup
from fachwerk_mcp.code.env import PythonEnv


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    return folder


@pytest.fixture(autouse=True)
def _no_django_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DJANGO_SETTINGS_MODULE", raising=False)


def message_of(root: Path, python: str = "python3", kind: str = "path") -> str:
    """Return the first message for a project that has no ty (no ty on the search path either)."""
    return ty_guide.first_message(ty_setup.inspect_ty(root, PythonEnv(python, kind)))


def fake_venv(base: Path, version: str = "3.12.3", django: str = "") -> str:
    """Make an environment folder with a `pyvenv.cfg` (and a Django distribution) and return its interpreter."""
    folder = base / "venv"
    (folder / "bin").mkdir(parents=True)
    (folder / "bin" / "python").write_text("", encoding="utf-8")
    (folder / "pyvenv.cfg").write_text(
        f"home = /usr/bin\nversion = {version}\n", encoding="utf-8"
    )
    site = folder / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True)
    if django:
        (site / f"Django-{django}.dist-info").mkdir()
    return str(folder / "bin" / "python")


@pytest.mark.usefixtures("no_path")
def test_a_small_pyproject_project_gets_its_facts_commands_configuration_and_decisions(
    root: Path,
) -> None:
    (root / "pyproject.toml").write_text(
        '[project]\nname = "x"\nrequires-python = ">=3.11"\n[project.optional-dependencies]\ndev = ["pytest"]\ndocs = ["sphinx"]\n',
        encoding="utf-8",
    )
    (root / "uv.lock").write_text("", encoding="utf-8")
    text = message_of(root)
    assert "- project interpreter: none found" in text
    assert "- ty: not found" in text
    assert "- ty configuration: none" in text
    assert (
        "- target Python version: >=3.11 (`requires-python` in `pyproject.toml`)"
        in text
    )
    assert "- layout: `pyproject.toml` in the project root" in text
    assert "- dependencies: uv (`uv.lock`)" in text
    assert "- Django: no" in text
    assert f"`uv add --dev ty=={ty_setup.TESTED_TY}`" in text
    assert f"ty {ty_setup.TESTED_TY} was tested with this server" in text
    assert "Configuration to write in `pyproject.toml`" in text
    assert "[tool.ty.rules]" in text
    assert "python-version" not in text.split("Decisions that belong", maxsplit=1)[0]
    assert "groups and extras found: dev, docs" in text
    assert "Proposed: a new `.venv`" in text
    assert text.endswith(
        "After setup call `setup_status`; no restart of the server is needed."
    )


@pytest.mark.usefixtures("no_path")
def test_a_flat_script_project_gets_a_ty_toml_with_the_version_of_the_interpreter(
    root: Path, tmp_path: Path
) -> None:
    (root / "tool.py").write_text("import requests\n", encoding="utf-8")
    (root / "requirements.txt").write_text("requests\n", encoding="utf-8")
    python = fake_venv(tmp_path, "3.10.4")
    text = message_of(root, python, "forced")
    assert (
        f"- project interpreter: {python} (Python 3.10.4; FACHWERK_MCP_PYTHON)" in text
    )
    assert "- layout: flat (no packaging files in the project root)" in text
    assert "- target Python version: not declared" in text
    assert "Configuration to write in `ty.toml`" in text
    block = text.split("Configuration to write in `ty.toml` (a proposal):\n")[1].split(
        "\n\nDecisions"
    )[0]
    config = tomllib.loads(block)
    assert config["environment"]["python-version"] == "3.10"
    assert config["rules"]["all"] == "ignore"
    assert "add the line `ty==" in text
    assert "`requirements-dev.txt` (a new file)" in text
    assert f"`{python} -m pip install ty==" in text
    assert "Proposed: the project interpreter" in text
    assert "Proposed: `ty.toml`" in text


@pytest.mark.usefixtures("no_path")
def test_the_tool_of_the_project_decides_the_commands(root: Path) -> None:
    (root / "poetry.lock").write_text("", encoding="utf-8")
    (root / "requirements-test.txt").write_text("pytest\n", encoding="utf-8")
    (root / "setup.py").write_text(
        'from setuptools import setup\nsetup(extras_require={"dev": []}, python_requires=">=3.9")\n',
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        "[tool.hatch.envs.lint]\ndependencies = []\n[dependency-groups]\ndev = []\n",
        encoding="utf-8",
    )
    text = message_of(root)
    assert "`poetry add --group dev ty==" in text
    assert "hatch environment the project interpreter belongs to" in text
    assert "environments: `lint`" in text
    assert "to the `dev` group of `[dependency-groups]`" in text
    assert "`extras_require`" in text
    assert "to `requirements-test.txt`" in text
    assert "- uv: " not in text.split("Configuration to write", maxsplit=1)[0]
    assert "- target Python version: >=3.9 (`python_requires` in `setup.py`)" in text


@pytest.mark.usefixtures("no_path")
def test_the_target_version_comes_from_setup_cfg(root: Path) -> None:
    (root / "setup.cfg").write_text(
        "[options]\npython_requires = >=3.8\n", encoding="utf-8"
    )
    facts = ty_probe.probe_project(root, "", "path", django=False)
    assert facts.requires_python == ">=3.8"
    assert facts.layout == "setup"


def test_a_django_project_gets_the_stubs_that_match_its_django(
    root: Path, tmp_path: Path
) -> None:
    (root / "manage.py").write_text("", encoding="utf-8")
    python = fake_venv(tmp_path, django="5.2.1")
    facts = ty_probe.probe_project(root, python, "forced", django=True)
    assert facts.django_version == "5.2.1"
    assert ty_guide.django_stubs_spec(facts) == "django-stubs~=5.2.0"
    setup = ty_setup.TySetup(root=root, searched=python, python_kind="forced")
    text = ty_guide.instructions(setup)
    assert "- Django: yes (Django 5.2.1; django-stubs not installed)" in text


def test_the_stubs_requirement_without_a_known_django_is_the_bare_name() -> None:
    facts = ty_probe.ProjectFacts(root=Path(), django=True)
    assert ty_guide.django_stubs_spec(facts) == "django-stubs"


def test_the_first_message_is_the_instructions_of_the_topic(root: Path) -> None:
    setup = ty_setup.TySetup(root=root)
    assert ty_guide.first_message(setup).endswith(ty_guide.instructions(setup))
    assert ty_guide.setup_guide(setup) == ty_guide.instructions(setup)
    assert ty_guide.instructions() == ty_guide.GENERIC_GUIDE


def test_an_installed_ty_names_its_own_version_in_the_commands(root: Path) -> None:
    setup = ty_setup.TySetup(root=root, program="/x/ty", origin="PATH", version="9.9.9")
    text = ty_guide.instructions(setup)
    assert "`ty==9.9.9`" in text
    assert "ty 9.9.9 is installed" in text


def test_the_restart_advice_is_corrected() -> None:
    text = ty_guide.GENERIC_GUIDE
    assert "call `restart_language_server` afterwards" not in text
    assert "restarts ty by itself (0.1 to 0.15 s)" in text
    assert "only a ty that hangs needs `restart_language_server`" in text
    assert "`ruff.toml`" in text


def test_the_guide_has_the_measured_advice_and_the_lists() -> None:
    text = ty_guide.GENERIC_GUIDE
    for word in (
        "With a wrong interpreter",
        "# type: ignore[code]",
        'all = "ignore"',
        "missing-union-attribute",
        "missing-module-member",
        "`pip index versions ty`",
        "no setuptools or pip",
        "`config_propose`",
        "`[environment] extra-paths`",
        "uv add --dev ty==<version>",
        "(PEP 735)",
        "[tool.hatch.envs.",
        "overrides",
    ):
        assert word in text
    assert text.count('unknown-argument = "error"') == 3


def test_the_django_configuration_is_s3_and_has_no_replace_imports() -> None:
    for block in (ty_guide.DJANGO_PYPROJECT_EXAMPLE, ty_guide.DJANGO_TY_TOML_EXAMPLE):
        table = tomllib.loads(block)
        flat = table.get("tool", {}).get("ty", table)
        assert flat["rules"] == {"missing-union-attribute": "ignore"}
        assert "analysis" not in flat
        (override,) = flat["overrides"]
        assert "**/conftest.py" in override["include"]
        assert set(override["rules"]) == {
            "missing-attribute",
            "missing-argument",
            "too-many-positional-arguments",
            "unknown-argument",
        }
    section = ty_guide.DJANGO_SECTION
    assert "replace-imports-with-any" in section
    assert "never `replace-imports-with-any`" in section
    assert "not recommended" not in section
    assert "typo in an ORM path" in section
    assert "many remaining findings" in section
    assert "only findings that a change brought new" in section
    assert "psycopg2" in section


def test_a_django_project_gets_s3_stubs_commands_and_the_decision(
    root: Path, tmp_path: Path
) -> None:
    (root / "manage.py").write_text("", encoding="utf-8")
    (root / "requirements.txt").write_text("Django>=5.2\n", encoding="utf-8")
    python = fake_venv(tmp_path, django="5.2.1")
    setup = ty_setup.TySetup(root=root, searched=python, python_kind="forced")
    text = ty_guide.instructions(setup)
    assert "add the line `django-stubs~=5.2.0`" in text
    assert "Commands for django-stubs" in text
    assert "django-stubs is not installed" in text
    assert 'missing-union-attribute = "ignore"' in text
    assert "replace-imports-with-any = [" not in text
    assert (
        'all = "ignore"'
        not in text.split("Configuration to write")[1].split("Decisions")[0]
    )
    assert "6. Is django-stubs installed in that environment" in text
    assert "Django (this project looks like a Django project)." in text


def test_a_flat_django_project_gets_s3_as_ty_toml_with_the_python_version(
    root: Path, tmp_path: Path
) -> None:
    (root / "manage.py").write_text("", encoding="utf-8")
    python = fake_venv(tmp_path, "3.11.2", django="4.2.9")
    facts = ty_probe.probe_project(root, python, "forced", django=True)
    config = tomllib.loads(ty_guide.config_block(facts))
    assert config["rules"]["missing-union-attribute"] == "ignore"
    assert config["environment"]["python-version"] == "3.11"
    assert ty_guide.django_stubs_spec(facts) == "django-stubs~=4.2.0"
