# Copyright 2026 Manfred Kaiser. Released under the MIT license.
# pylint: disable=abstract-method  # the stubs of ToolboxSurface that the resolver does not call stay stubs
"""The target of a tool resolved against a project (`code/toolbox/targets.py`)."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import selector
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox import targets
from fachwerk_mcp.code.toolbox.files import FileAccess
from fachwerk_mcp.code.toolbox.helpers import ToolError
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface
from fachwerk_mcp.code.toolbox.targets import Targets
from fachwerk_mcp.projects.paths import DEFAULT_PROTECTED
from tests.support.projects import write_files
from tests.toolbox.support_reading import PLAIN_PYPROJECT

if TYPE_CHECKING:
    from pathlib import Path

MODELS = (
    "class Article:\n"
    "    @property\n"
    "    def title(self) -> str:\n"
    "        return 't'\n"
    "\n"
    "    @title.setter\n"
    "    def title(self, value: str) -> None:\n"
    "        pass\n"
    "\n"
    "    def headline(self) -> str:\n"
    "        return 'h'\n"
)
TWINS = (
    "class First:\n    def run(self) -> int:\n        return 1\n\n\n"
    "class Second:\n    def run(self) -> int:\n        return 2\n"
)
FILES = {
    "pkg/__init__.py": "",
    "pkg/models.py": MODELS,
    "pkg/services.py": "def slugify() -> str:\n    return 's'\n",
    "pkg/tools.py": "def utils() -> int:\n    return 1\n",
    "utils/__init__.py": "",
    "twins.py": TWINS,
}


class TargetBox(Targets, ToolboxSurface):
    """The resolver on the surface: nothing else of the toolbox is needed."""


@pytest.fixture
def box(tmp_path: Path) -> TargetBox:
    root = tmp_path / "proj"
    root.mkdir()
    write_files(root, {"pyproject.toml": PLAIN_PYPROJECT, **FILES})
    files = FileAccess(root, DEFAULT_PROTECTED)
    index = Index(root, skip=files.is_secret)
    index.build()
    return TargetBox.create(files, index, python=sys.executable)


def refusal(box: TargetBox, target: str, *, write: bool = False) -> str:
    with pytest.raises(ToolError) as caught:
        box.resolve_target(target, write=write)
    return str(caught.value)


def test_an_empty_target_is_the_project(box: TargetBox) -> None:
    assert box.resolve_target("").kind == targets.PROJECT


@pytest.mark.parametrize(
    ("text", "kind", "rel"),
    [
        ("pkg/models.py", targets.FILE, "pkg/models.py"),
        ("models.py", targets.FILE, "pkg/models.py"),
        ("pkg", targets.FOLDER, "pkg"),
        ("pkg/", targets.FOLDER, "pkg"),
    ],
)
def test_a_bare_word_that_names_a_file_or_a_folder_is_that_place(
    box: TargetBox, text: str, kind: str, rel: str
) -> None:
    found = box.resolve_target(text)
    assert (found.kind, found.rel) == (kind, rel)


def test_a_folder_that_is_not_there_is_refused(box: TargetBox) -> None:
    assert "There is no folder nope/" in refusal(box, "nope/")


def test_a_symbol_in_a_file_is_found_by_its_name_path_or_the_end_of_it(
    box: TargetBox,
) -> None:
    exact = box.resolve_target("pkg/models.py:Article.headline")
    short = box.resolve_target("pkg/models.py:headline")
    assert exact.kind == targets.SYMBOL
    assert [sym["q"] for _, sym in exact.matches] == ["Article.headline"]
    assert short.matches == exact.matches


def test_a_name_that_a_file_has_twice_gives_both_for_reading(box: TargetBox) -> None:
    found = box.resolve_target("pkg/models.py:Article.title")
    assert [sym["l"] for _, sym in found.matches] == [2, 6]


def test_a_name_that_a_file_has_twice_is_refused_for_writing_with_both_as_targets(
    box: TargetBox,
) -> None:
    message = refusal(box, "pkg/models.py:Article.title", write=True)
    assert "is ambiguous (2 matches)" in message
    assert "pkg/models.py:Article.title#1 (line 2, @property)" in message
    assert "pkg/models.py:Article.title#2 (line 6, @title.setter)" in message
    assert "Nothing was written." in message
    assert message.splitlines()[-1] == (
        'Next: target="pkg/models.py:Article.title#1" | "pkg/models.py:Article.title#2"'
    )


def test_the_ordinal_picks_one_of_the_twins(box: TargetBox) -> None:
    found = box.resolve_target("pkg/models.py:Article.title#2", write=True)
    assert [sym["l"] for _, sym in found.matches] == [6]


def test_an_ordinal_beyond_the_twins_is_refused(box: TargetBox) -> None:
    assert "has 2 definition(s) named Article.title, not 3" in refusal(
        box, "pkg/models.py:Article.title#3"
    )


def test_a_bare_name_is_found_in_the_whole_project(box: TargetBox) -> None:
    found = box.resolve_target("slugify")
    assert [(rel, sym["q"]) for rel, sym in found.matches] == [
        ("pkg/services.py", "slugify")
    ]


def test_a_bare_name_of_several_files_is_all_of_them_for_reading_and_refused_for_writing(
    box: TargetBox,
) -> None:
    assert [sym["q"] for _, sym in box.resolve_target("run").matches] == [
        "First.run",
        "Second.run",
    ]
    message = refusal(box, "run", write=True)
    assert "is ambiguous (2 matches)" in message
    assert 'Next: target="twins.py:First.run" | "twins.py:Second.run"' in message


def test_a_word_that_is_a_folder_and_a_name_is_refused_with_both(
    box: TargetBox,
) -> None:
    message = refusal(box, "utils")
    assert "utils is a path and a definition at once" in message
    assert 'Next: target="utils" | "pkg/tools.py:utils"' in message


def test_an_ordinal_needs_a_path(box: TargetBox) -> None:
    message = refusal(box, "title#2")
    assert "needs a path" in message
    assert "pkg/models.py:Article.headline#2" in message


def test_a_name_that_does_not_exist_is_refused_with_a_similar_one(
    box: TargetBox,
) -> None:
    message = refusal(box, "Artikle")
    assert "No file, folder or definition named Artikle" in message
    assert "Did you mean pkg/models.py:Article" in message


def test_a_span_of_lines_names_its_file(box: TargetBox) -> None:
    found = box.resolve_target("models.py:3-8")
    assert (found.kind, found.rel, found.first, found.last) == (
        targets.LINES,
        "pkg/models.py",
        3,
        8,
    )


def test_a_library_is_named_without_looking_at_the_project(box: TargetBox) -> None:
    found = box.resolve_target("pkg:requests.api:Session.get")
    assert (found.kind, found.module, found.parts) == (
        targets.PACKAGE,
        "requests.api",
        ("Session", "get"),
    )


def test_a_text_that_is_no_target_is_refused_with_what_a_target_is(
    box: TargetBox,
) -> None:
    assert selector.TARGET_HELP in refusal(box, "pkg/models.py:")
