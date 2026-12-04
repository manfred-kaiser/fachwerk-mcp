# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""`read_library_source`: the source of installed packages and of the standard library of the interpreter of the project, nothing else."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.libs import library_roots, stdlib_dirs
from fachwerk_mcp.code.toolbox import FileAccess, Toolbox, ToolError

if TYPE_CHECKING:
    from pathlib import Path

LONG = "".join(f"def f{n}() -> int:\n    return {n}\n\n\n" for n in range(150))


@pytest.fixture
def env(tmp_path: Path) -> Path:
    """Build a virtual environment with a package, a long module and a link to a file outside the library folders."""
    venv = tmp_path / "venv"
    site = venv / "lib" / "python3.12" / "site-packages"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").symlink_to(sys.executable)
    (site / "toylib").mkdir(parents=True)
    (site / "toylib" / "__init__.py").write_text(
        "from toylib.api import get\n", encoding="utf-8"
    )
    (site / "toylib" / "api.py").write_text(
        'class Session:\n    def send(self, url: str) -> str:\n        """Send."""\n        return url\n\n\ndef get(url: str) -> str:\n    """Fetch a url."""\n    return Session().send(url)\n',
        encoding="utf-8",
    )
    (site / "toylib" / "deep").mkdir()
    (site / "toylib" / "deep" / "inner.py").write_text(
        "NEEDLE = 'Find Me'\n", encoding="utf-8"
    )
    (site / "longmod.py").write_text(LONG, encoding="utf-8")
    (tmp_path / "secret.py").write_text("TOKEN = 'outside'\n", encoding="utf-8")
    (site / "toylib" / "escape.py").symlink_to(tmp_path / "secret.py")
    return venv


@pytest.fixture
def box(tmp_path: Path, env: Path) -> Toolbox:
    project = tmp_path / "proj"
    project.mkdir()
    (project / "a.py").write_text("x = 1\n", encoding="utf-8")
    index = Index(project)
    index.build()
    return Toolbox.create(
        FileAccess(project), index, python=str(env / "bin" / "python")
    )


def test_a_module_is_shown_with_its_label_and_numbered_lines(box: Toolbox) -> None:
    text = box.read_library_source("toylib.api")
    assert text.startswith("[library] toylib/api.py (")
    assert "1: class Session:" in text
    assert "def get(url: str) -> str:" in text


def test_a_symbol_is_shown_with_its_lines(box: Toolbox) -> None:
    text = box.read_library_source("toylib.api", symbol="Session.send")
    assert "[library] toylib/api.py:2-4 Session.send" in text
    assert '3:         """Send."""' in text
    assert "def get" not in text


def test_a_name_inside_a_module_works_like_module_and_symbol(box: Toolbox) -> None:
    assert "Fetch a url" in box.read_library_source("toylib.api.get")


def test_a_missing_symbol_names_what_exists(box: Toolbox) -> None:
    with pytest.raises(ToolError, match=r"Definitions: Session, Session\.send, get"):
        box.read_library_source("toylib.api", symbol="nope")


def test_a_long_module_gives_the_outline_and_a_range_gives_lines(box: Toolbox) -> None:
    outline = box.read_library_source("longmod")
    assert "[600 lines in total" in outline
    ranged = box.read_library_source("longmod", offset=5, limit=2)
    assert ranged.splitlines()[1].startswith("5: ")
    assert "continue with offset=7" in ranged
    tail = box.read_library_source("longmod", offset=-2)
    assert "[library] longmod.py (600 lines)" in tail


def test_a_search_covers_the_whole_package_case_insensitively(box: Toolbox) -> None:
    text = box.read_library_source("toylib", search="find me")
    assert "1 hits" in text
    assert "toylib/deep/inner.py:1: NEEDLE = 'Find Me'" in text


def test_a_search_in_a_module_stays_in_the_module(box: Toolbox) -> None:
    text = box.read_library_source("toylib.api", search="session")
    assert "toylib/api.py" in text
    assert "deep" not in text


def test_a_symlink_that_leaves_the_library_folders_is_never_read(box: Toolbox) -> None:
    assert "TOKEN" not in box.read_library_source("toylib", search="outside")
    with pytest.raises(ToolError):
        box.read_library_source("toylib.escape")


@pytest.mark.parametrize(
    "name",
    ["", "..", "../secret", "toylib/api", "a.b.c.d", "/etc/passwd", "os.system;"],
)
def test_names_that_are_no_installed_module_are_refused(
    box: Toolbox, name: str
) -> None:
    with pytest.raises(ToolError, match="is not installed"):
        box.read_library_source(name)


def test_the_project_itself_is_not_a_library(box: Toolbox) -> None:
    with pytest.raises(ToolError, match="is not installed"):
        box.read_library_source("a")


def test_the_answer_is_cut_at_max_chars(box: Toolbox) -> None:
    text = box.read_library_source("longmod", offset=1, limit=500, max_chars=500)
    assert len(text) < 700
    assert "more" in text.splitlines()[-1] or "[" in text.splitlines()[-1]


def test_the_standard_library_of_the_base_interpreter_is_found(tmp_path: Path) -> None:
    prefix = tmp_path / "base"
    stdlib = prefix / "lib" / "python3.12"
    (stdlib).mkdir(parents=True)
    (stdlib / "toyjson.py").write_text(
        "def loads(s):\n    return s\n", encoding="utf-8"
    )
    (prefix / "bin").mkdir()
    venv = tmp_path / "v"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").symlink_to(sys.executable)
    (venv / "pyvenv.cfg").write_text(f"home = {prefix / 'bin'}\n", encoding="utf-8")
    python = str(venv / "bin" / "python")
    assert stdlib in stdlib_dirs(python)
    assert stdlib in library_roots(python)
    project = tmp_path / "p"
    project.mkdir()
    index = Index(project)
    index.build()
    box = Toolbox.create(FileAccess(project), index, python=python)
    assert "def loads(s):" in box.read_library_source("toyjson")


def test_without_a_known_interpreter_nothing_is_read(tmp_path: Path) -> None:
    project = tmp_path / "p"
    project.mkdir()
    index = Index(project)
    index.build()
    box = Toolbox.create(FileAccess(project), index, python="/nonexistent/bin/python")
    with pytest.raises(ToolError, match="is not installed"):
        box.read_library_source("json")
