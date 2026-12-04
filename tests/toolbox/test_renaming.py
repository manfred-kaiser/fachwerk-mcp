# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""`rename_symbol`: the two modes, the refusals and their texts, the scope-based rename and the language-server rename (a scripted hub answers the edits).

The gate refusal of a rename (all or nothing) is tested with the write gate in `test_write_gate.py`.
"""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING
from unittest import mock

import pytest

from fachwerk_mcp.code.toolbox import ToolError
from fachwerk_mcp.lsp.client import LspUnavailableError
from fachwerk_mcp.lsp.hub import LspHub
from fachwerk_mcp.lsp.models import (
    Answer,
    FileEdit,
    Position,
    Range,
    ResourceOp,
    TextEdit,
    WorkspaceEdit,
)
from tests.lsp.support import real_hub, ty_program
from tests.toolbox.support_writing import build_project, make_box, snapshot

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.toolbox.support_writing import Box

SHAPES = '''"""Shapes."""


class Shape:
    """A shape."""

    def area(self) -> int:
        """Return the area."""
        return 0

    def describe(self) -> str:
        """Describe the shape."""
        return f"{self.area()}"


class Square(Shape):
    """A square."""

    def __init__(self, side: int) -> None:
        """Create the square."""
        self.side = side

    def area(self) -> int:
        """Return the area."""
        return self.side * self.side


def total(shapes: list[Shape]) -> int:
    """Return the total area."""
    area = 0
    for shape in shapes:
        area += shape.area()
    return area
'''
NOTES = '"""Notes on slugify_title."""\n\n# slugify_title is used in views\nNAME = "slugify_title"\n'
TWINS_A = "def helper() -> int:\n    return 1\n"
TWINS_B = "def helper() -> int:\n    return 2\n"
USER_A = "from twins_a import helper\n\n\ndef use_a() -> int:\n    return helper()\n"
USER_B = "from twins_b import helper\n\n\ndef use_b() -> int:\n    return helper()\n"
EXTRA = {
    "pkg/shapes.py": SHAPES,
    "pkg/notes.py": NOTES,
    "twins_a.py": TWINS_A,
    "twins_b.py": TWINS_B,
    "user_a.py": USER_A,
    "user_b.py": USER_B,
}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return build_project(tmp_path / "shop", EXTRA)


@pytest.fixture
def box(root: Path) -> Box:
    return make_box(root)


def read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


# -- the answers of the two modes
def test_a_function_is_renamed_in_every_file_that_uses_it(root: Path, box: Box) -> None:
    answer = box.rename_symbol("slugify_title", "make_slug")
    assert answer.startswith("Renamed slugify_title -> make_slug: 5 places in 3 files.")
    assert "Only references to this definition (scopes of the syntax)" in answer
    assert "def make_slug" in read(root, "pkg/services.py")
    assert "slugify_title" not in read(root, "pkg/services.py")
    assert "make_slug" in read(root, "pkg/views.py")
    assert "import make_slug" in read(root, "tests/test_services.py")
    assert [c.rel for c in box.changes] == [
        "pkg/services.py",
        "pkg/views.py",
        "tests/test_services.py",
    ]
    assert len(box.history) == 1, "the files of one rename are one group for undo"
    assert len(box.history[0]) == 3
    assert "make_slug" in str(box.index.files["pkg/services.py"]["symbols"])
    assert "FOLLOW make_slug" in answer


def test_text_occurrences_stay_and_the_answer_names_the_search_for_them(
    root: Path, box: Box
) -> None:
    answer = box.rename_symbol("slugify_title", "make_slug")
    assert read(root, "pkg/notes.py") == NOTES
    assert (
        "Strings, comments, docstrings, templates and files outside the index were left alone: check with grep for slugify_title."
        in answer
    )
    by_name = box.rename_symbol("make_slug", "slugify", mode="by_name")
    assert "check with grep for make_slug" in by_name
    assert read(root, "pkg/notes.py") == NOTES


def test_a_method_is_renamed_with_its_family_and_a_local_of_the_same_name_stays(
    root: Path, box: Box
) -> None:
    answer = box.rename_symbol("Shape.area", "surface")
    shapes = read(root, "pkg/shapes.py")
    assert "def surface(self)" in shapes
    assert shapes.count("def surface") == 2, "the override is renamed with it"
    assert 'f"{self.surface()}"' in shapes
    assert "    area = 0" in shapes, "a local variable is not a reference"
    assert "area += shape.area()" in shapes
    assert "Not renamed (receiver unknown" in answer
    assert "pkg/shapes.py:32  area += shape.area()  [receiver: shape]" in answer


def test_by_name_renames_every_identifier_of_that_name(root: Path, box: Box) -> None:
    answer = box.rename_symbol("area", "surface", mode="by_name")
    shapes = read(root, "pkg/shapes.py")
    assert "By name (every identifier of that name)." in answer
    assert "shape.surface()" in shapes
    assert "    surface = 0" in shapes
    assert "area" in shapes, "the docstrings and comments are text, not identifiers"
    assert "area" not in re.sub(r'""".*?"""', "", shapes, flags=re.DOTALL)


def test_an_ambiguous_name_lists_the_definitions(root: Path, box: Box) -> None:
    before = snapshot(root)
    answer = box.rename_symbol("helper", "assist")
    assert answer.startswith("helper is ambiguous (2 definitions): ")
    assert "twins_a.py:helper" in answer
    assert "twins_b.py:helper" in answer
    assert 'mode="by_name"' in answer
    assert snapshot(root) == before


def test_a_path_names_the_definition_and_leaves_its_twin_alone(
    root: Path, box: Box
) -> None:
    box.rename_symbol("twins_a.py:helper", "assist")
    assert "def assist" in read(root, "twins_a.py")
    assert "import assist" in read(root, "user_a.py")
    assert read(root, "twins_b.py") == TWINS_B
    assert read(root, "user_b.py") == USER_B


def test_a_path_limits_the_scope(root: Path, box: Box) -> None:
    answer = box.rename_symbol("helper", "assist", path="twins_b.py")
    assert answer.startswith("Renamed helper -> assist")
    assert read(root, "twins_a.py") == TWINS_A
    assert "def assist" in read(root, "twins_b.py")


def test_by_name_with_a_folder_changes_only_that_folder(root: Path, box: Box) -> None:
    build_project(root, {"sub/one.py": "def helper() -> int:\n    return 3\n"})
    box = make_box(root)
    box.rename_symbol("helper", "assist", path="sub", mode="by_name")
    assert "def assist" in read(root, "sub/one.py")
    assert read(root, "twins_a.py") == TWINS_A


def test_an_attribute_assigned_only_through_self_can_be_renamed(
    root: Path, box: Box
) -> None:
    answer = box.rename_symbol("Article.price", "cost")
    assert answer.startswith("Renamed Article.price -> cost: 1 places in 1 files.")
    assert "self.cost = price" in read(root, "pkg/models.py")


def test_the_answer_warns_when_the_new_name_already_occurs_in_a_file(
    box: Box,
) -> None:
    answer = box.rename_symbol("Comment.text", "title")
    assert "Warning: title already occurs in pkg/models.py." in answer


# -- refusals
@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("slugify_title", "not valid", "Both names must be valid identifiers"),
        ("slugify_title", "class", "Both names must be valid identifiers"),
        ("not valid", "other", "Both names must be valid identifiers"),
        ("slugify_title", "slugify_title", "The names are the same."),
        (
            "gibtsnicht",
            "other",
            'No definition named gibtsnicht in the index. Only definitions can be renamed by symbol; to rename every identifier of that name use mode="by_name".',
        ),
        (
            "pkg/models.py:Article.nope",
            "other",
            "No definition named pkg/models.py:Article.nope",
        ),
        ("Article.nope", "other", "No place of Article.nope found."),
    ],
)
def test_a_rename_that_cannot_be_done_says_why_and_writes_nothing(
    root: Path, box: Box, old: str, new: str, expected: str
) -> None:
    before = snapshot(root)
    try:
        answer = box.rename_symbol(old, new)
    except ToolError as error:
        answer = str(error)
    assert expected in answer
    assert snapshot(root) == before


def test_a_name_that_exists_in_the_same_scope_is_refused(root: Path, box: Box) -> None:
    before = snapshot(root)
    answer = box.rename_symbol("slugify_title", "published_titles")
    assert answer == (
        "published_titles already exists (pkg/services.py): choose another name. Nothing was renamed."
    )
    answer = box.rename_symbol("Article.publish", "headline")
    assert answer == (
        "headline already exists in Article (pkg/models.py): choose another name. Nothing was renamed."
    )
    assert snapshot(root) == before


def test_modes_and_the_same_name_in_by_name_mode(box: Box) -> None:
    assert box.rename_symbol("slugify_title", "x", mode="both") == (
        "mode is 'symbol' (only this definition) or 'by_name' (every identifier of that name)."
    )
    assert box.rename_symbol("slugify_title", "slugify_title", mode="by_name") == (
        "The names are the same."
    )
    assert box.rename_symbol("gibtsnicht", "x", mode="by_name") == (
        "No occurrence of gibtsnicht in the code."
    )


def test_a_file_as_scope_must_be_python(box: Box) -> None:
    with pytest.raises(ToolError, match="understands only Python files"):
        box.rename_symbol("slugify_title", "x", path="notes.txt")


def test_by_name_asks_for_a_path_when_it_would_change_too_many_files(
    tmp_path: Path,
) -> None:
    many = {f"many/m{n}.py": "def spread() -> int:\n    return 1\n" for n in range(41)}
    root = build_project(tmp_path / "wide", many)
    box = make_box(root)
    before = snapshot(root)
    answer = box.rename_symbol("spread", "scatter", mode="by_name")
    assert answer == "spread occurs in 41 files. Narrow it down with path."
    assert snapshot(root) == before


# -- the language server
@pytest.fixture
def hub() -> Iterator[LspHub]:
    with LspHub(configs={}) as hub:
        yield hub


def word_edits(root: Path, name: str, new: str, files: list[str]) -> WorkspaceEdit:
    """Return the edits a server would send: every spelling of `name` in the files."""
    found = []
    for rel in files:
        edits = tuple(
            TextEdit(
                Range(Position(number, m.start() + 1), Position(number, m.end() + 1)),
                new,
            )
            for number, row in enumerate(read(root, rel).split("\n"), 1)
            for m in re.finditer(rf"\b{name}\b", row)
        )
        found.append(FileEdit(rel, edits))
    return WorkspaceEdit(tuple(found))


def with_server(answer: Answer[WorkspaceEdit] | Exception) -> mock.Mock:
    """Make the hub offer a usable server whose rename gives `answer` (or raises it); return the operations."""
    operations = mock.Mock()
    if isinstance(answer, Exception):
        operations.rename.side_effect = answer
    else:
        operations.rename.return_value = answer
    patches = [
        mock.patch.object(LspHub, "problem", return_value=""),
        mock.patch.object(LspHub, "operations", return_value=operations),
    ]
    for patch in patches:
        patch.start()
    return operations


@pytest.fixture(autouse=True)
def stop_patches() -> Iterator[None]:
    yield
    mock.patch.stopall()


def test_the_edits_of_the_language_server_are_taken_when_they_fit(
    root: Path, hub: LspHub
) -> None:
    files = ["pkg/services.py", "pkg/views.py", "tests/test_services.py"]
    edit = word_edits(root, "slugify_title", "make_slug", files)
    operations = with_server(Answer(edit))
    box = make_box(root, hub=hub)
    answer = box.rename_symbol("slugify_title", "make_slug")
    assert "Only references to this definition (language server)." in answer
    assert answer.startswith("Renamed slugify_title -> make_slug: 5 places in 3 files.")
    operations.rename.assert_called_once()
    args = operations.rename.call_args.args
    assert args == ("pkg/services.py", 11, 5, "make_slug"), "the name in `def name`"
    assert "def make_slug" in read(root, "pkg/services.py")
    assert "import make_slug" in read(root, "tests/test_services.py")


def test_the_language_server_and_the_syntax_give_the_same_files(
    tmp_path: Path, hub: LspHub
) -> None:
    syntax_root = build_project(tmp_path / "a", EXTRA)
    server_root = build_project(tmp_path / "b", EXTRA)
    make_box(syntax_root).rename_symbol("slugify_title", "make_slug")
    files = ["pkg/services.py", "pkg/views.py", "tests/test_services.py"]
    with_server(Answer(word_edits(server_root, "slugify_title", "make_slug", files)))
    make_box(server_root, hub=hub).rename_symbol("slugify_title", "make_slug")
    assert snapshot(syntax_root) == snapshot(server_root)


def test_the_column_is_counted_in_characters_after_the_definition_keyword(
    root: Path, hub: LspHub
) -> None:
    operations = with_server(Answer(WorkspaceEdit()))
    box = make_box(root, hub=hub)
    box.rename_symbol("Square", "Quad")
    args = operations.rename.call_args.args
    assert args[:3] == (
        "pkg/shapes.py",
        16,
        7,
    ), "`class Square`: the name starts at column 7"


@pytest.mark.parametrize(
    "bad_edit",
    [
        # the new text is not the new name
        WorkspaceEdit(
            (
                FileEdit(
                    "pkg/services.py",
                    (TextEdit(Range(Position(12, 5), Position(12, 18)), "other"),),
                ),
            )
        ),
        # the range does not hold the old name
        WorkspaceEdit(
            (
                FileEdit(
                    "pkg/services.py",
                    (TextEdit(Range(Position(12, 1), Position(12, 4)), "make_slug"),),
                ),
            )
        ),
        # a file that is not in the index
        WorkspaceEdit(
            (
                FileEdit(
                    "elsewhere.py",
                    (TextEdit(Range(Position(1, 1), Position(1, 14)), "make_slug"),),
                ),
            )
        ),
        # a file that is not Python
        WorkspaceEdit(
            (
                FileEdit(
                    "notes.txt",
                    (TextEdit(Range(Position(1, 1), Position(1, 14)), "make_slug"),),
                ),
            )
        ),
        # a file operation is more than the rename asked for
        WorkspaceEdit((), (ResourceOp("delete", "pkg/views.py"),)),
    ],
    ids=["new-text", "range", "not-indexed", "not-python", "file-operation"],
)
def test_edits_that_do_not_fit_the_code_are_not_used(
    root: Path, hub: LspHub, bad_edit: WorkspaceEdit
) -> None:
    with_server(Answer(bad_edit))
    box = make_box(root, hub=hub)
    answer = box.rename_symbol("slugify_title", "make_slug")
    assert "(scopes of the syntax)" in answer
    assert "language server" not in answer
    assert "def make_slug" in read(root, "pkg/services.py")
    assert "notes.txt" not in [c.rel for c in box.changes]


def test_a_server_that_cannot_answer_is_a_notice_and_the_syntax_takes_over(
    root: Path, hub: LspHub
) -> None:
    with_server(
        Answer(
            WorkspaceEdit(),
            "language-server checks unavailable: it crashed twice",
            degraded=True,
        ),
    )
    answer = make_box(root, hub=hub).rename_symbol("slugify_title", "make_slug")
    assert (
        "(scopes of the syntax). (language-server checks unavailable: it crashed twice)"
        in answer
    )
    assert "def make_slug" in read(root, "pkg/services.py")


def test_a_server_that_raises_is_the_same(root: Path, hub: LspHub) -> None:
    with_server(LspUnavailableError("the server did not start"))
    answer = make_box(root, hub=hub).rename_symbol("slugify_title", "make_slug")
    assert "language-server checks unavailable: the server did not start" in answer
    assert "def make_slug" in read(root, "pkg/services.py")


def test_a_server_that_is_not_usable_is_said_so_with_the_reason(
    root: Path, hub: LspHub
) -> None:
    with mock.patch.object(
        LspHub, "problem", return_value="the program `ty` was not found"
    ):
        answer = make_box(root, hub=hub).rename_symbol("slugify_title", "make_slug")
    assert (
        "language-server checks unavailable: the program `ty` was not found" in answer
    )
    assert "def make_slug" in read(root, "pkg/services.py")


def test_without_a_hub_the_syntax_renames_and_nothing_is_said_about_a_server(
    box: Box,
) -> None:
    answer = box.rename_symbol("slugify_title", "make_slug")
    assert "language" not in answer


def test_a_definition_the_syntax_cannot_find_in_its_file_goes_to_the_scopes(
    root: Path, hub: LspHub
) -> None:
    operations = with_server(Answer(WorkspaceEdit()))
    box = make_box(root, hub=hub)
    box.rename_symbol(
        "Article.price", "cost"
    )  # assigned through `self`: no definition to ask about
    operations.rename.assert_not_called()
    assert "self.cost" in read(root, "pkg/models.py")


# -- the real server
def test_the_real_ty_renames_like_the_syntax(tmp_path: Path) -> None:
    if ty_program() is None:
        pytest.skip("ty is not installed next to the interpreter or on PATH")
    root = build_project(tmp_path / "real", EXTRA)
    with real_hub(lambda _root: sys.executable) as real:
        answer = make_box(root, hub=real).rename_symbol("slugify_title", "make_slug")
    assert answer.startswith("Renamed slugify_title -> make_slug: 5 places in 3 files.")
    assert "(language server)" in answer, answer
    assert "def make_slug" in read(root, "pkg/services.py")
    assert read(root, "pkg/notes.py") == NOTES


def test_the_scan_for_places_stops_after_its_time_limit(tmp_path: Path) -> None:
    # pylint: disable=protected-access
    extra = {
        f"pkg/use_{n}.py": "from pkg.shapes import Shape\n\n\ndef f(s: Shape) -> int:\n    return s.area()\n"
        for n in range(20)
    }
    root = build_project(tmp_path / "proj", {**EXTRA, **extra})
    box = make_box(root)
    targets = box._reference_targets("Shape.area")
    full, _unique, _texts = box._target_places(targets[0])
    assert box.places_skipped == 0
    cut, _unique, _texts = box._target_places(targets[0], 0.0)
    assert box.places_skipped > 0
    assert len(cut) < len(full)


def test_a_rename_is_one_undo_group_also_when_the_history_is_full(box: Box) -> None:
    for number in range(35):
        box.write(f"pkg/extra_{number}.py", "", f"VALUE_{number} = {number}\n")
    box.rename_symbol("slugify_title", "make_slug")
    assert len(box.history[-1]) == 3, "the three files of the rename are the last group"
    assert [entry[0] for entry in box.history[-2]] == ["pkg/extra_34.py"]
