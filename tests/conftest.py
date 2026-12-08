# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Shared fixtures: every test runs in its own XDG folders and never touches the real home."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp import doctor
from fachwerk_mcp.settings import warn_deprecated
from fachwerk_mcp.storage.dirs import Dirs

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _fresh_level_warnings() -> None:
    """Let every test see the warning about a deprecated level name again (it is printed once per process)."""
    warn_deprecated.cache_clear()


@pytest.fixture(autouse=True)
def _no_active_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the virtual environment the suite was started from: a test that looks for the environment of a project must not find that of the caller."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)


@pytest.fixture(autouse=True)
def _empty_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Give every test an empty home folder: the clients a person has installed (`~/.claude`, `~/.cursor`, ...) must not change what a test finds."""
    home = tmp_path / "_home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))


@pytest.fixture(autouse=True)
def _own_xdg_folders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the XDG folders at the test: what a test remembers (the Python of a project, settings) must never land in the real configuration of the person who runs the suite."""
    base = tmp_path / "_xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(base / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(base / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(base / "cache"))


#: the real function, for the tests of the start of an entry
real_entry_start = doctor.entry_start_checks
real_runnable = doctor.runnable


@pytest.fixture(autouse=True)
def _no_entry_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not start the program an entry names (`uvx fachwerk-mcp stdio` would reach for the network): the tests that look at the start of an entry use the fixture `entry_start`."""
    monkeypatch.setattr(doctor, "entry_start_checks", lambda *_a, **_k: [])


@pytest.fixture(autouse=True)
def _commands_as_written(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep `fachwerk-mcp ...` in advice as it is written, whatever is on the search path of the machine that runs the tests (`runnable` is tested on its own)."""
    monkeypatch.setattr(doctor, "runnable", lambda text: text)


@pytest.fixture
def entry_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the checks start the program an entry names."""
    monkeypatch.setattr(doctor, "entry_start_checks", real_entry_start)


@pytest.fixture
def dirs(tmp_path: Path) -> Dirs:
    base = tmp_path / "xdg"
    return Dirs.from_environment(
        {
            "XDG_CONFIG_HOME": str(base / "config"),
            "XDG_STATE_HOME": str(base / "state"),
            "XDG_CACHE_HOME": str(base / "cache"),
        }
    )


#: the ty configuration of the projects of the tests (the server needs one: the ty of the project, see `fachwerk_mcp.code.ty_setup`)
TY_TOML = '[rules]\nmissing-argument = "error"\n'


@pytest.fixture
def ty_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """Name the interpreter of this suite as the interpreter of the projects: its environment has the ty program."""
    monkeypatch.setenv("FACHWERK_MCP_PYTHON", sys.executable)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Create a small Python project: `demo/` with a package, a test and a secret."""
    root = tmp_path / "work" / "demo"
    (root / "src" / "demo").mkdir(parents=True)
    (root / "src" / "demo" / "__init__.py").write_text("VALUE = 1\n")
    (root / "tests").mkdir()
    (root / "tests" / "test_demo.py").write_text(
        "def test_it() -> None:\n    assert True\n"
    )
    (root / "pyproject.toml").write_text('[project]\nname = "demo"\n')
    (root / ".env").write_text("SECRET=1\n")
    (root / "ty.toml").write_text(TY_TOML)
    return root
