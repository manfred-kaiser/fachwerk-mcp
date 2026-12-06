# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The requirement ty: what the project has of it, the answer while something is missing, and the instructions for the language model."""

from __future__ import annotations

import shutil
import sys
import tomllib
from pathlib import Path

import pytest

from fachwerk_mcp.code import ty_guide, ty_setup
from fachwerk_mcp.code.env import PythonEnv
from fachwerk_mcp.toolsets.code import manual

TY = shutil.which("ty", path=str(Path(sys.executable).parent))
needs_ty = pytest.mark.skipif(
    TY is None, reason="ty is not installed next to the interpreter"
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    return folder


def env_of(python: str, kind: str = "forced") -> PythonEnv:
    return PythonEnv(python, kind)


def plain(root: Path) -> ty_setup.TySetup:
    """Return the setup of a folder that has no ty (only the root counts for the instructions)."""
    return ty_setup.TySetup(root=root)


@needs_ty
def test_a_project_with_ty_and_a_configuration_is_set_up(root: Path) -> None:
    (root / "ty.toml").write_text(
        '[rules]\nmissing-argument = "error"\n', encoding="utf-8"
    )
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert setup.ready
    assert not setup.missing()
    assert setup.program == TY
    assert setup.origin == ty_setup.PROJECT_ORIGIN
    assert setup.version[0].isdigit()
    assert setup.config == "ty.toml"
    assert setup.origin_text == f"ty {setup.version}, project"
    assert "missing-argument" in setup.rules
    assert "too-many-positional-arguments" in setup.rules


@needs_ty
def test_the_configuration_may_be_in_pyproject_toml(root: Path) -> None:
    (root / "pyproject.toml").write_text(
        '[project]\nname = "x"\n\n[tool.ty.rules]\nmissing-argument = "error"\n',
        encoding="utf-8",
    )
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert setup.config == "pyproject.toml [tool.ty]"
    assert setup.ready


@needs_ty
def test_a_pyproject_without_a_ty_table_is_no_configuration(root: Path) -> None:
    (root / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert setup.ready, setup.missing()
    assert not setup.config
    assert "missing-argument" in setup.rules
    assert "too-many-positional-arguments" in setup.rules


@pytest.mark.usefixtures("no_path")
def test_without_the_program_the_searched_interpreter_is_named(
    root: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "venv" / "bin"
    folder.mkdir(parents=True)
    (folder / "python").symlink_to(sys.executable)
    (root / "ty.toml").write_text("", encoding="utf-8")
    setup = ty_setup.inspect_ty(root, env_of(str(folder / "python")))
    assert not setup.program
    item = setup.missing()[0]
    assert len(setup.missing()) == 1
    assert "the ty program was not found" in item
    assert str(folder / "python") in item


@needs_ty
def test_a_ty_on_the_path_counts_and_says_where_it_came_from(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other" / "bin"
    other.mkdir(parents=True)
    (other / "python").symlink_to(sys.executable)
    onpath = tmp_path / "onpath"
    onpath.mkdir()
    (onpath / "ty").symlink_to(TY or "")
    monkeypatch.setenv("PATH", str(onpath))
    monkeypatch.setattr(ty_setup, "server_python", lambda: "")
    (root / "ty.toml").write_text("", encoding="utf-8")
    setup = ty_setup.inspect_ty(root, env_of(str(other / "python")))
    assert setup.program == str(onpath / "ty")
    assert setup.origin == ty_setup.PATH_ORIGIN
    assert setup.origin_text.endswith(", PATH")


@needs_ty
def test_the_ty_installed_with_the_server_is_used_when_the_project_has_none(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other" / "bin"
    other.mkdir(parents=True)
    (other / "python").symlink_to(sys.executable)
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    setup = ty_setup.inspect_ty(root, env_of(str(other / "python")))
    assert setup.program == TY
    assert setup.origin == ty_setup.BUNDLED_ORIGIN
    assert setup.origin_text.endswith(", bundled")
    assert setup.ready, setup.missing()


@needs_ty
def test_a_missing_environment_is_named(
    root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    onpath = tmp_path / "onpath"
    onpath.mkdir()
    (onpath / "ty").symlink_to(TY or "")
    monkeypatch.setenv("PATH", str(onpath))
    (root / "ty.toml").write_text("", encoding="utf-8")
    setup = ty_setup.inspect_ty(root, PythonEnv("python3", "path"))
    assert not setup.environment
    assert any("environment" in item for item in setup.missing())
    (root / "ty.toml").write_text('[environment]\npython = "/usr"\n', encoding="utf-8")
    assert ty_setup.inspect_ty(root, PythonEnv("python3", "path")).environment


@needs_ty
def test_a_rule_that_is_switched_off_is_named(root: Path) -> None:
    (root / "ty.toml").write_text(
        '[rules]\nmissing-argument = "ignore"\ntoo-many-positional-arguments = "warn"\n',
        encoding="utf-8",
    )
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert setup.ignored == ("missing argument",)
    assert not setup.ready
    assert "missing-argument" not in setup.rules


@needs_ty
def test_a_rule_name_the_installed_ty_does_not_know_is_skipped_not_an_error(
    root: Path,
) -> None:
    (root / "ty.toml").write_text("", encoding="utf-8")
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    known = {name for names in ty_setup.RULE_CONCEPTS.values() for name in names}
    assert setup.rules
    assert set(setup.rules) <= known
    # exactly one of the two names of the attribute rule exists in a given version
    assert len({"unresolved-attribute", "missing-attribute"} & set(setup.rules)) == 1


@needs_ty
def test_the_cache_looks_again_when_a_file_changes(root: Path) -> None:
    cache = ty_setup.TyCache()
    env = env_of(sys.executable)
    first = cache.get(root, env)
    assert first.ready
    assert cache.get(root, env) is first
    (root / "ty.toml").write_text(
        '[rules]\nmissing-argument = "ignore"\n', encoding="utf-8"
    )
    second = cache.get(root, env)
    assert second is not first
    assert not second.ready


@pytest.mark.usefixtures("no_path")
def test_the_first_message_names_what_is_missing_and_carries_the_instructions(
    root: Path,
) -> None:
    setup = ty_setup.inspect_ty(root, PythonEnv("python3", "path"))
    text = ty_guide.first_message(setup)
    assert text.startswith(
        "fachwerk-mcp is not usable: ty is not set up for this project."
    )
    assert "the ty program was not found (searched: " in text
    assert "no environment" in text
    assert "How to fix it" in text
    assert text.endswith("`fachwerk_info` with the topic `setup`.")


def test_the_guide_is_the_manual_topic_setup() -> None:
    assert manual.answer("setup") == ty_guide.GENERIC_GUIDE
    assert "setup" in manual.topic_list()


def test_the_django_section_only_for_a_django_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DJANGO_SETTINGS_MODULE", raising=False)
    assert "Django (this project" not in ty_guide.setup_guide(plain(tmp_path))
    assert "Django (this project" not in ty_guide.setup_guide(None)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\ndependencies = ["requests"]\n', encoding="utf-8"
    )
    assert not ty_setup.is_django(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\ndependencies = ["Django>=5"]\n', encoding="utf-8"
    )
    assert "Django (this project" in ty_guide.setup_guide(plain(tmp_path))
    (tmp_path / "pyproject.toml").unlink()
    assert not ty_setup.is_django(tmp_path)
    (tmp_path / "manage.py").write_text("", encoding="utf-8")
    assert ty_setup.is_django(tmp_path)
    (tmp_path / "manage.py").unlink()
    monkeypatch.setenv("DJANGO_SETTINGS_MODULE", "x.settings")
    assert ty_setup.is_django(tmp_path)


@needs_ty
def test_the_status_text_reports_each_point(root: Path) -> None:
    green = ty_guide.status_text(ty_setup.inspect_ty(root, env_of(sys.executable)))
    assert green.startswith("ty is set up")
    assert "ty program: found, ty " in green
    assert "ty configuration: none (not needed" in green
    assert "environment: found" in green
    assert "rules active: yes (" in green
    (root / "ty.toml").write_text(
        '[rules]\nmissing-argument = "ignore"\n', encoding="utf-8"
    )
    missing = ty_guide.status_text(ty_setup.inspect_ty(root, env_of(sys.executable)))
    assert missing.startswith("ty is NOT set up")
    assert "ty configuration: ty.toml" in missing
    assert "rules active: NO, switched off: missing argument" in missing
    assert "Missing:\n- the rule for the missing argument is switched off" in missing
    assert "Requirements" not in missing


@needs_ty
def test_all_ignore_with_the_rules_set_to_error_is_a_working_configuration(
    root: Path,
) -> None:
    rules = "".join(
        f'{name} = "error"\n'
        for name in (
            "missing-attribute",
            "missing-union-attribute",
            "missing-module-member",
            "missing-argument",
            "too-many-positional-arguments",
            "import-not-found",
        )
    )
    (root / "ty.toml").write_text(f'[rules]\nall = "ignore"\n{rules}', encoding="utf-8")
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert setup.ready, setup.missing()
    assert set(setup.rules) >= {
        "missing-attribute",
        "missing-union-attribute",
        "missing-module-member",
        "missing-argument",
        "too-many-positional-arguments",
        "import-not-found",
    }


@needs_ty
def test_all_ignore_without_the_rules_switches_them_off(root: Path) -> None:
    (root / "ty.toml").write_text(
        '[rules]\nall = "ignore"\nmissing-argument = "error"\n', encoding="utf-8"
    )
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert not setup.ready
    assert "too many arguments" in setup.ignored
    assert "missing argument" not in setup.ignored


@needs_ty
def test_the_optional_rules_may_be_off_and_the_django_recommendation_is_ready(
    root: Path,
) -> None:
    (root / "ty.toml").write_text(
        '[analysis]\nreplace-imports-with-any = ["django", "django.**"]\n\n[rules]\nmissing-union-attribute = "ignore"\nunknown-argument = "ignore"\n\n'
        '[[overrides]]\ninclude = ["**/tests/**"]\n[overrides.rules]\nmissing-attribute = "ignore"\n',
        encoding="utf-8",
    )
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert setup.ready, setup.missing()
    assert "missing-union-attribute" not in setup.rules
    assert "unknown-argument" not in setup.rules
    assert "missing-argument" in setup.rules


def test_unknown_argument_is_a_rule_of_the_selection() -> None:
    assert (
        "unknown-argument"
        in ty_setup.RULE_CONCEPTS["keyword argument that does not exist"]
    )


@pytest.mark.usefixtures("no_path")
def test_without_program_and_configuration_the_rules_are_unknown_and_no_alias_is_listed(
    root: Path,
) -> None:
    setup = ty_setup.inspect_ty(root, PythonEnv("python3", "path"))
    assert not setup.rules
    text = ty_guide.status_text(setup)
    assert "rules active: unknown (no ty program)" in text
    assert "unresolved-import" not in text


def test_the_guide_has_a_section_for_a_project_without_pyproject_toml() -> None:
    text = ty_guide.SETUP_GUIDE
    assert "Project without pyproject.toml" in text
    assert "`ty.toml` in the project root, not in `[tool.ty]`" in text
    assert "`python_requires`" in text
    assert "`python-version`" in text
    config = tomllib.loads(ty_guide.NO_PYPROJECT_EXAMPLE)
    assert config["environment"]["python-version"] == "3.12"
    assert config["rules"]["all"] == "ignore"


def test_the_guide_names_the_missing_setuptools_as_a_gap_of_the_environment() -> None:
    text = ty_guide.SETUP_GUIDE
    assert "no setuptools or pip" in text
    assert "`import-not-found` for `setuptools`" in text
    assert "gap of the environment" in text


def test_the_guide_says_that_monorepos_are_not_supported() -> None:
    text = ty_guide.SETUP_GUIDE
    assert (
        "One project root is one project with one interpreter. "
        "Repositories with several independent packages (monorepos) are not supported."
    ) in text
    assert "read from the project root" in text


def test_the_guide_sends_a_venv_elsewhere_through_config_propose_and_the_user() -> None:
    text = ty_guide.SETUP_GUIDE
    assert "`.venv`, `venv`, `env`, `.conda`" in text
    assert "`config_propose`" in text
    assert '{"python": "<absolute path of the interpreter>"}' in text
    assert "`fachwerk-mcp config approve <id>`" in text
    assert "decision of the user, not of the language model" in text


@needs_ty
def test_a_core_rule_switched_off_by_an_override_for_other_than_tests_is_named(
    root: Path,
) -> None:
    (root / "ty.toml").write_text(
        '[[overrides]]\ninclude = ["scripts/**"]\n[overrides.rules]\nmissing-argument = "ignore"\n',
        encoding="utf-8",
    )
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert not setup.ready
    assert not setup.ignored
    assert setup.overridden == ("missing argument",)
    assert any("`[[overrides]]` entry" in item for item in setup.missing())
    assert "missing-argument" in setup.rules
    assert "NO, switched off: missing argument" in ty_guide.status_text(setup)


@needs_ty
def test_an_override_without_include_and_one_with_all_ignore_count(root: Path) -> None:
    (root / "ty.toml").write_text(
        '[[overrides]]\n[overrides.rules]\nall = "ignore"\n', encoding="utf-8"
    )
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert not setup.ready
    assert "missing argument" in setup.overridden


@needs_ty
def test_overrides_for_tests_may_switch_the_core_rules_off(root: Path) -> None:
    (root / "pyproject.toml").write_text(
        '[tool.ty.rules]\nmissing-union-attribute = "ignore"\n\n[[tool.ty.overrides]]\n'
        'include = ["**/tests/**", "**/conftest.py"]\n[tool.ty.overrides.rules]\n'
        'missing-attribute = "ignore"\nmissing-argument = "ignore"\n'
        'too-many-positional-arguments = "ignore"\nunknown-argument = "ignore"\n',
        encoding="utf-8",
    )
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert setup.ready, setup.missing()
    assert not setup.overridden
    assert "missing-argument" in setup.rules


@needs_ty
def test_a_configuration_that_ty_rejects_blocks_and_shows_the_message_of_ty(
    root: Path,
) -> None:
    (root / "ty.toml").write_text('[src]\nroot = "x"\n', encoding="utf-8")
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert not setup.ready
    assert "unknown field `root`" in setup.config_error
    assert setup.config_error.startswith("ty failed")
    assert any("ty does not accept the configuration" in i for i in setup.missing())
    (root / "ty.toml").write_text("[x", encoding="utf-8")
    assert (
        "unclosed table"
        in ty_setup.inspect_ty(root, env_of(sys.executable)).config_error
    )


@needs_ty
def test_a_valid_configuration_has_no_error_and_ty_names_the_environment_it_chose(
    root: Path,
) -> None:
    (root / "ty.toml").write_text("", encoding="utf-8")
    setup = ty_setup.inspect_ty(root, env_of(sys.executable))
    assert not setup.config_error
    assert setup.uses
    assert all(item.endswith("site-packages") for item in setup.uses)
