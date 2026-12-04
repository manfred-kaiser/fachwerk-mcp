# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# pylint: disable=abstract-method  # the stubs of ToolboxSurface that the reading tools do not call stay stubs
"""Fixtures of the reading tool tests (overview, references, search_tools): a toolbox made of the three mixins over a project folder in a temporary directory.

The stubs of other groups that the reading tools call are replaced by small test doubles: `git` (a file listing that follows a list of ignore patterns, or a refusal when the
folder is no repository) and `_target_places` (the places a rename would touch, which the follow-up text uses to find the users of a definition).
"""

from __future__ import annotations

import fnmatch
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox.files import FileAccess
from fachwerk_mcp.code.toolbox.git_tools import GIT_FAILED
from fachwerk_mcp.code.toolbox.helpers import ToolError
from fachwerk_mcp.code.toolbox.overview import OverviewTools
from fachwerk_mcp.code.toolbox.references import ReferenceTools
from fachwerk_mcp.code.toolbox.search_tools import SearchTools
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface
from fachwerk_mcp.projects.paths import DEFAULT_PROTECTED
from tests.support.projects import target_places, write_files
from tests.support.sources import HELPER_EXECUTES, HELPER_RETURN, SAMPLE_MODULE_HEAD

if TYPE_CHECKING:
    from collections.abc import Callable

    from fachwerk_mcp.code.refs import RefTarget
    from fachwerk_mcp.code.rename import Place

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
#: the sample project of the tools (a small blog) and the corpus of project folders and syntax
CODEPROJ = FIXTURES / "codeproj"
CORPUS = FIXTURES / "corpus"
#: a pyproject.toml that makes a folder a project without any tool configuration
PLAIN_PYPROJECT = "[project]\nname = 'p'\nversion = '1'\n"
#: one module with variables, classes, overloads, a property and SQL (the line numbers the tests name are those of this text)
SAMPLE_MODULE = SAMPLE_MODULE_HEAD + HELPER_EXECUTES + HELPER_RETURN


class ReadingBox(OverviewTools, ReferenceTools, SearchTools, ToolboxSurface):
    """The mixins of the group on the surface; the stubs of the other groups stay stubs except for the two test doubles below."""

    #: whether the folder counts as a git repository for the file listing (`git ls-files`)
    repository: bool = False
    #: `fnmatch` patterns of the files and folders the double treats as ignored by git
    ignored: tuple[str, ...] = ()

    def git(self, arguments: list[str]) -> str:
        """Answer only `ls-files -co ...` (all files that are not ignored, NUL separated) or `GIT_FAILED` when the folder is no repository."""
        if not self.repository:
            return f"{GIT_FAILED}: not a git repository"
        if arguments[:1] != ["ls-files"]:
            return f"{GIT_FAILED}: unsupported in the test double"
        names = sorted(
            path.relative_to(self.root).as_posix()
            for path in self.root.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(self.root).parts
        )
        kept = [
            name
            for name in names
            if not any(
                fnmatch.fnmatch(part, pattern)
                for pattern in self.ignored
                for part in name.split("/")
            )
        ]
        return "".join(f"{name}\0" for name in kept)

    def _target_places(
        self,
        target: RefTarget,
        seconds: float | None = None,
    ) -> tuple[list[Place], bool, dict[str, str]]:
        """Return the places of a definition the way the rename module does: its definitions in the class family and the uses the syntax assigns to it."""
        del seconds  # the double always scans everything
        return target_places(self.files, self.index, target, self._family(target))


def make_box(root: Path, extra_protected: tuple[str, ...] = ()) -> ReadingBox:
    """Return a toolbox over the folder with a fresh index (secret files are not indexed); `extra_protected` adds file name patterns to the protected ones."""
    files = FileAccess(root, (*DEFAULT_PROTECTED, *extra_protected))
    index = Index(root, skip=files.is_secret)
    index.build()
    return ReadingBox.create(files, index, python=sys.executable)


def project_box(root: Path, files: dict[str, str]) -> ReadingBox:
    """Write a small project (a plain `pyproject.toml` and the given files) and return a toolbox over it."""
    root.mkdir(parents=True, exist_ok=True)
    write_files(root, {"pyproject.toml": PLAIN_PYPROJECT, **files})
    return make_box(root)


def copy_project(source: Path, root: Path) -> ReadingBox:
    """Copy a project of the fixtures (without tool caches) to `root` and return a toolbox over it."""
    shutil.copytree(source, root, ignore=shutil.ignore_patterns(".ruff_cache"))
    return make_box(root)


def error_text(call: Callable[[], str]) -> str:
    """Return what a tool call answers, or the text of the `ToolError` it raises (both go to the model)."""
    try:
        return call()
    except ToolError as error:
        return str(error)
