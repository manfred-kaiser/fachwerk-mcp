# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`find_references` and `find_implementations`: a use counts for a definition only when imports, scopes and the receiver say so."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import ToolError
from tests.support.projects import write_files
from tests.support.sources import IMPLEMENTATION_FILES as IMPLEMENTATIONS
from tests.support.sources import REFERENCE_FILES
from tests.toolbox.support_reading import (
    CORPUS,
    copy_project,
    project_box,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.toolbox.support_reading import ReadingBox

HEADINGS = ("assigned", "likely", "possible", "No assigned", "References to")


@pytest.fixture
def refs(tmp_path: Path) -> ReadingBox:
    """Three modules: a function and a class family used through imports, and an unrelated module with the same names."""
    return project_box(tmp_path / "proj", REFERENCE_FILES)


def rows(report: str, group: str) -> list[str]:
    """Return the rows under the heading that starts with `group`."""
    found: list[str] = []
    on = False
    for line in report.splitlines():
        if line.startswith(HEADINGS):
            on = line.startswith(group)
        elif on and line.startswith("pkg/"):
            found.append(line)
    return found


# -- module level definitions
def test_a_function_is_found_through_imports_aliases_and_modules_only(
    refs: ReadingBox,
) -> None:
    report = refs.find_references("pkg/core.py:probe")
    sure = "\n".join(rows(report, "assigned"))
    assert "pkg/core.py:9 in other" in sure
    assert "pkg/__init__.py:1" in sure
    assert "pkg/user.py:3" in sure
    assert "pkg/user.py:8 in one" in sure
    assert "pkg/user.py:17 in three" in sure
    assert "pkg/user.py:13" not in sure, "a local variable of the same name"
    assert "pkg/user.py:14" not in sure
    assert "unrelated.py" not in report, "same name in a module that does not import it"
    assert report.startswith("References to pkg/core.py:4-5 function probe\n")


def test_the_other_probe_has_its_own_uses(refs: ReadingBox) -> None:
    report = refs.find_references("pkg/unrelated.py:probe")
    assert "pkg/unrelated.py:13 in Printer.run" in report
    assert "pkg/user.py" not in report
    assert "pkg/core.py" not in report


def test_a_plain_name_with_two_definitions_says_so(refs: ReadingBox) -> None:
    report = refs.find_references("probe")
    assert (
        "2 definitions have this name; Class.name or path.py:name narrows it down."
        in report
    )
    assert "pkg/unrelated.py:13" in report
    assert "pkg/user.py:8" in report


def test_a_path_narrows_the_search_to_a_file_or_folder(refs: ReadingBox) -> None:
    report = refs.find_references("pkg/core.py:probe", path="pkg/user.py")
    assert "pkg/user.py:8" in report
    assert "pkg/core.py:9" not in report
    assert "pkg/__init__.py" not in report
    assert "pkg/user.py:8" in refs.find_references("pkg/core.py:probe", path="pkg")
    with pytest.raises(ToolError):
        refs.find_references("probe", path="../x")


# -- members of classes
def test_self_super_and_the_class_name_count_within_the_family(
    refs: ReadingBox,
) -> None:
    report = refs.find_references("Base.report")
    sure = "\n".join(rows(report, "assigned"))
    assert "pkg/core.py:17 in Base.call" in sure
    assert "pkg/core.py:22 in Child.report" in sure, "super().report() in a subclass"
    assert "pkg/user.py:22 in Mine.go" in sure, "self.report() in a subclass of Base"
    assert "pkg/user.py:27 in four" in sure, "Base.report"
    assert "[override]" in sure
    assert "unrelated.py" not in sure, "self.report() of an unrelated class"


def test_an_unknown_receiver_is_only_possible_and_says_what_it_is(
    refs: ReadingBox,
) -> None:
    report = refs.find_references("Base.report")
    maybe = "\n".join(rows(report, "possible"))
    assert "pkg/user.py:26" in maybe
    assert "[receiver: thing]" in maybe
    assert (
        "receiver unknown; code_read with view=refs and precise checks more precisely"
        in report
    )


def test_a_member_of_an_unrelated_class_stays_out(refs: ReadingBox) -> None:
    report = refs.find_references("Printer.report")
    assert "pkg/unrelated.py:14" in report
    assert "pkg/user.py:22" not in "\n".join(rows(report, "assigned"))


def test_an_unknown_receiver_is_likely_when_the_name_has_one_definition(
    tmp_path: Path,
) -> None:
    box = project_box(
        tmp_path / "proj",
        {
            "a.py": "class Only:\n    def special(self):\n        return 1\n",
            "b.py": "def go(thing):\n    return thing.special()\n",
        },
    )
    report = box.find_references("Only.special")
    assert "likely, the name belongs to this definition only in the project" in report
    assert "b.py:2 in go:  return thing.special()  [receiver: thing]" in report


# -- names without a definition
def test_a_name_without_a_definition_is_searched_by_name(refs: ReadingBox) -> None:
    assert refs.find_references("status_code") == (
        "status_code is not used in the indexed Python files."
    )
    write_files(refs.root, {"pkg/extra.py": "import json\n\nDATA = json.loads('1')\n"})
    refs.index.refresh("pkg/extra.py")
    report = refs.find_references("loads")
    assert "No definition in the project; searched by name." in report
    assert "pkg/extra.py:3" in report
    with pytest.raises(ToolError):
        refs.find_references("Mine.nothing")


def test_a_search_by_name_stops_at_the_limit_and_says_so(tmp_path: Path) -> None:
    box = project_box(
        tmp_path / "proj",
        {f"m{n:02d}.py": "import json\n\nX = json.loads('1')\n" for n in range(70)},
    )
    report = box.find_references("loads")
    assert "[stopped at 60 of 70 candidates, narrow down with path]" in report
    assert len(report.splitlines()) == 62


def test_so_many_definitions_of_a_name_are_searched_by_name(tmp_path: Path) -> None:
    files = {f"m{n:02d}.py": f"def twin():\n    return {n}\n" for n in range(31)}
    files["use.py"] = "import m00\n\nVALUE = m00.twin()\n"
    box = project_box(tmp_path / "proj", files)
    report = box.find_references("twin")
    assert report.startswith(
        "31 definitions have this name; searched by name, Class.name"
    )
    assert "use.py:3 in (module level):  VALUE = m00.twin()" in report


def test_a_long_list_of_uses_is_cut_and_says_how_to_narrow_down(tmp_path: Path) -> None:
    calls = "".join(f"    core.work({n})\n" for n in range(70))
    box = project_box(
        tmp_path / "proj",
        {
            "core.py": "def work(x):\n    return x\n",
            "user.py": f"import core\n\n\ndef many():\n{calls}",
        },
    )
    report = box.find_references("core.py:work")
    assert "assigned (70):" in report
    assert "[10 more, narrow down with path]" in report


# -- the corpus
def test_references_of_a_model_reach_the_view_and_the_foreign_key(
    tmp_path: Path,
) -> None:
    box = copy_project(CORPUS / "django_site", tmp_path / "proj")
    text = box.find_references("Product")
    assert "shop/views.py:5" in text
    assert "shop/models.py:28" in text


def test_references_follow_the_import_through_the_package(tmp_path: Path) -> None:
    box = copy_project(CORPUS / "srclib", tmp_path / "proj")
    text = box.find_references("add")
    assert "src/mathlib/__init__.py:3" in text
    assert "tests/test_core.py:8" in text


def test_references_cross_the_project_border_of_a_monorepo(tmp_path: Path) -> None:
    box = copy_project(CORPUS / "monorepo", tmp_path / "proj")
    text = box.find_references("shout")
    assert "services/api/api/handlers.py:3" in text
    assert "services/api/api/handlers.py:8" in text


# -- find_implementations


@pytest.fixture
def impl(tmp_path: Path) -> ReadingBox:
    """Shapes and stores: two classes named `Shape`, a protocol and classes that fit it by names."""
    return project_box(tmp_path / "proj", IMPLEMENTATIONS)


def test_a_class_lists_its_direct_and_indirect_subclasses(impl: ReadingBox) -> None:
    report = impl.find_implementations("app/base.py:Shape")
    assert "Subclasses of Shape" in report
    for name in ("Square", "Cube", "Round", "Ball"):
        assert name in report
    assert "[via Square]" in report
    assert "Mine" not in report, "inherits from the other Shape"
    assert "Fit by names only" not in report, "not a protocol"


def test_a_method_lists_overrides_and_the_classes_that_inherit_it(
    impl: ReadingBox,
) -> None:
    report = impl.find_implementations("app/base.py:Shape.area")
    assert "app/shapes.py:5 Square.area  [overrides]" in report
    assert "Ball.area  [overrides (indirectly)]" in report
    assert "inherit area without overriding it: Cube" in report
    assert "Mine" not in report


def test_a_method_that_is_inherited_everywhere_says_so(impl: ReadingBox) -> None:
    report = impl.find_implementations("app/shapes.py:Round.name")
    assert "inherit name without overriding it: Ball" in report


def test_a_protocol_adds_the_classes_that_only_fit_by_name(impl: ReadingBox) -> None:
    report = impl.find_implementations("Store")
    assert "No subclass in the project." in report
    assert "Fit by names only" in report
    assert "MemoryStore" in report
    assert "Half" not in report, "has only `save`"
    member = impl.find_implementations("Store.save")
    assert "MemoryStore" in member
    assert "Half" in member


def test_names_that_are_unclear_or_unknown_are_told(impl: ReadingBox) -> None:
    unclear = impl.find_implementations("Shape")
    assert unclear.startswith("2 definitions have this name: ")
    assert "Class.name or path.py:name narrows it down." in unclear
    assert impl.find_implementations("nothing").startswith(
        "No class and no method named nothing.",
    )
    with pytest.raises(ToolError):
        impl.find_implementations("Area.nothing")
    assert "No subclass" in impl.find_implementations("Area.area")


def test_the_report_is_cut_at_max_chars(impl: ReadingBox) -> None:
    short = impl.find_implementations("app/base.py:Shape", max_chars=500)
    assert len(short) <= 700


def test_a_search_by_name_skips_a_file_that_vanished_or_does_not_parse(
    refs: ReadingBox,
) -> None:
    write_files(
        refs.root,
        {
            "pkg/gone.py": "import json\n\nX = json.loads('1')\n",
            "pkg/ok.py": "import json\n\nY = json.loads('2')\n",
        },
    )
    refs.index.build()
    (refs.root / "pkg" / "gone.py").unlink()
    report = refs.find_references("loads")
    assert "pkg/ok.py:3" in report
    assert "gone.py" not in report
    (refs.root / "pkg" / "unrelated.py").unlink()
    assert "pkg/user.py:8" in refs.find_references("pkg/core.py:probe")
