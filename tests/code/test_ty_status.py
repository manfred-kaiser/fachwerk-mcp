# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`setup_status`: what ty says about the project (sweep, environment, version, rule names, configuration errors), run with the real ty."""

from __future__ import annotations

import shutil
import stat
import sys
import venv
from pathlib import Path

import pytest

from fachwerk_mcp.code import ty_guide, ty_probe, ty_setup
from fachwerk_mcp.code.env import PythonEnv

TY = shutil.which("ty", path=str(Path(sys.executable).parent))
SYSTEM_PYTHON = shutil.which("python3", path="/usr/bin")
needs_ty = pytest.mark.skipif(
    TY is None, reason="ty is not installed next to the interpreter"
)
RULES = (
    '[rules]\nall = "ignore"\nimport-not-found = "error"\nmissing-argument = "error"\n'
    'missing-attribute = "error"\ntoo-many-positional-arguments = "error"\n'
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "ty.toml").write_text(RULES, encoding="utf-8")
    return folder


def report(root: Path) -> str:
    setup = ty_setup.inspect_ty(root, PythonEnv(sys.executable, "forced"))
    return ty_guide.status_text(setup, ty_guide.live_checks(setup))


@needs_ty
def test_missing_packages_make_the_environment_incomplete_but_the_status_stays_ready(
    root: Path,
) -> None:
    (root / "app.py").write_text(
        "import zz_missing_one\nimport zz_missing_one.sub\nfrom zz_missing_two import x\nimport json\n",
        encoding="utf-8",
    )
    text = report(root)
    assert text.startswith("ty is set up")
    assert (
        "environment: incomplete (3 unresolved imports in 2 modules, sorted below)"
        in text
    )
    assert "packages that are not installed: zz_missing_one (imported in app.py" in text
    assert "ty check over the project: 3 findings" in text
    assert "environment: found\n" not in text


@needs_ty
def test_a_complete_environment_is_reported_as_such(root: Path) -> None:
    (root / "app.py").write_text("import json\n", encoding="utf-8")
    text = report(root)
    assert "environment: found, no unresolved imports" in text
    assert "0 findings" in text


@needs_ty
def test_at_most_ten_package_names_are_named(root: Path) -> None:
    (root / "app.py").write_text(
        "".join(f"import zz_pkg_{n:02d}\n" for n in range(13)), encoding="utf-8"
    )
    text = report(root)
    assert "13 unresolved imports" in text
    assert text.count("zz_pkg_") == 10
    assert "and 3 more" in text


@needs_ty
def test_the_version_and_the_rule_names_are_reported(root: Path) -> None:
    text = report(root)
    assert f"ty version: {ty_probe_version(root)}; rule names: all 8 known" in text


def ty_probe_version(root: Path) -> str:
    return ty_setup.inspect_ty(root, PythonEnv(sys.executable, "forced")).version


@needs_ty
def test_a_rule_without_a_name_in_this_ty_is_named() -> None:
    setup = ty_setup.TySetup(
        root=Path(),
        program="/x/ty",
        version="0.0.1",
        names_known=True,
        unknown_concepts=("missing argument",),
    )
    assert (
        "7 of 8 known, this ty has no rule for: missing argument"
        in ty_guide.status_text(setup)
    )


@needs_ty
def test_an_unknown_rule_name_in_the_configuration_is_shown_as_a_warning(
    root: Path,
) -> None:
    (root / "ty.toml").write_text(RULES + 'no-such-rule = "error"\n', encoding="utf-8")
    text = report(root)
    assert "ty warning about the configuration: " in text
    assert "no-such-rule" in text


@needs_ty
def test_a_rejected_configuration_shows_the_message_of_ty_word_for_word(
    root: Path,
) -> None:
    (root / "ty.toml").write_text('[src]\nroot = "x"\n', encoding="utf-8")
    text = report(root)
    assert text.startswith("ty is NOT set up")
    assert "ty does not accept the configuration:\nty failed" in text
    assert "unknown field `root`" in text


@needs_ty
@pytest.mark.skipif(SYSTEM_PYTHON is None, reason="no system python3")
def test_a_ty_outside_every_environment_sees_the_packages_of_the_project(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ty that lives elsewhere (a copy on PATH, the one installed with the server) is started with the environment of the project interpreter: packages of the project are known to it."""
    onpath = tmp_path / "onpath"
    onpath.mkdir()
    shutil.copy(TY or "", onpath / "ty")
    venv.create(tmp_path / "project-venv", with_pip=False)
    python = str(tmp_path / "project-venv" / "bin" / "python")
    (site,) = (tmp_path / "project-venv" / "lib").glob("python*/site-packages")
    (site / "extpkg").mkdir()
    (site / "extpkg" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "app.py").write_text(
        "import extpkg\n\nprint(extpkg.VALUE)\n", encoding="utf-8"
    )
    monkeypatch.setenv("PATH", f"{onpath}:/usr/bin")
    monkeypatch.setattr(ty_setup, "server_python", lambda: "")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    setup = ty_setup.inspect_ty(root, PythonEnv(python, "forced"))
    assert setup.origin == ty_setup.PATH_ORIGIN
    assert str(site) in setup.uses
    live = ty_guide.live_checks(setup)
    assert not live.mismatch
    assert live.sweep.unresolved == 0
    assert "WARNING" not in ty_guide.status_text(setup, live)


@needs_ty
def test_no_warning_when_ty_finds_the_environment_of_the_project(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIRTUAL_ENV", str(Path(sys.executable).parent.parent))
    assert "WARNING" not in report(root)


def test_a_sweep_that_takes_too_long_is_cut_off(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slow = tmp_path / "slow"
    slow.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    slow.chmod(slow.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(ty_probe, "SWEEP_SECONDS", 0.2)
    result = ty_probe.sweep(str(slow), root)
    assert not result.ran
    assert "timeout after 0.2 s" in result.reason


def test_nothing_is_run_without_a_program(root: Path) -> None:
    setup = ty_setup.TySetup(root=root)
    assert ty_guide.live_checks(setup) == ty_guide.LiveChecks()


@needs_ty
def test_unresolved_imports_are_sorted_into_own_modules_and_missing_packages(
    root: Path,
) -> None:
    (root / "tests").mkdir()
    (root / "tools").mkdir()
    (root / "tests" / "sibling.py").write_text("X = 1\n", encoding="utf-8")
    (root / "tools" / "run.py").write_text(
        "import sibling\nimport zz_optional\n", encoding="utf-8"
    )
    text = report(root)
    assert "modules of the project itself: sibling (in `tests`)" in text
    assert 'extra-paths = ["tests"]' in text
    assert (
        "packages that are not installed: zz_optional (imported in tools/run.py)"
        in text
    )
    assert "`[[overrides]]`" in text


@needs_ty
def test_findings_that_stay_are_explained_next_to_the_numbers(root: Path) -> None:
    (root / "app.py").write_text("import json\njson.nope\n", encoding="utf-8")
    text = report(root)
    assert "the gate reports only findings that a change brings new" in text
