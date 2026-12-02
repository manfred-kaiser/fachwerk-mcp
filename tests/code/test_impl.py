# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Implementations of a class or a method: subclasses, overrides, inherited members and structural fits."""

from __future__ import annotations

import pytest

from fachwerk_mcp.code.impl import (
    MAX_DEPTH,
    MAX_SHOWN,
    MAX_STRUCTURAL,
    Subclass,
    descendants,
    is_abstract,
    member_line,
    public_methods,
    render,
    structural,
)
from tests.code.miniproject import MiniProject
from tests.support.sources import IMPLEMENTATION_FILES as FILES


@pytest.fixture
def demo() -> MiniProject:
    return MiniProject(FILES)


def report(project: MiniProject, spec: str) -> str:
    return render(
        project.target(spec), project.records, project.subclasses(), project.base_of
    )


def test_a_class_lists_its_direct_and_indirect_subclasses(demo: MiniProject) -> None:
    text = report(demo, "app/base.py:Shape")
    assert text.startswith("Subclasses of Shape (app/base.py:10-15):")
    for name in ("Square", "Cube", "Round", "Ball"):
        assert name in text
    assert "[via Square]" in text
    assert "Mine" not in text  # it inherits from the other Shape
    assert "Fit by names only" not in text  # not a protocol


def test_a_method_lists_overrides_and_the_classes_that_inherit_it(
    demo: MiniProject,
) -> None:
    text = report(demo, "app/base.py:Shape.area")
    assert "app/shapes.py:5 Square.area  [overrides]" in text
    assert "Ball.area  [overrides (indirectly)]" in text
    assert "inherit area without overriding it: Cube" in text
    assert "Mine" not in text


def test_a_method_that_is_inherited_everywhere_says_so(demo: MiniProject) -> None:
    text = report(demo, "app/shapes.py:Round.name")
    assert text.startswith("Implementations of Round.name")
    assert "inherit name without overriding it: Ball" in text
    assert "overrides" not in text


def test_a_protocol_adds_the_classes_that_only_fit_by_name(demo: MiniProject) -> None:
    text = report(demo, "app/base.py:Store")
    assert "No subclass in the project." in text
    assert "Fit by names only (all public methods of the class)" in text
    assert "app/stores.py:2 MemoryStore" in text
    assert "Half" not in text  # has only `save`
    member = report(demo, "app/base.py:Store.save")
    assert "Fit by names only (the method save)" in member
    assert "MemoryStore" in member
    assert "Half" in member


def test_a_method_nobody_overrides_has_no_subclass_line(demo: MiniProject) -> None:
    assert "No subclass in the project." in report(demo, "app/stores.py:Area.area")


def test_the_other_shape_has_its_own_family(demo: MiniProject) -> None:
    text = report(demo, "other/shape.py:Shape")
    assert "other/shape.py:6 Mine(Shape)" in text
    assert "Square" not in text


def test_subclasses_of_the_same_name_count_only_when_the_bases_name_the_class() -> None:
    project = MiniProject(
        {
            "a.py": "class Base: ...\n",
            "b.py": "class Base: ...\n\n\nclass Kid(Base): ...\n",
            "c.py": "from a import Base\n\n\nclass Other(Base): ...\n",
        }
    )
    kids = descendants(("a.py", "Base"), project.subclasses(), project.base_of)
    # `Kid` in b.py names the Base of its own file: not a subclass of a.py's Base
    assert [s.key for s in kids] == [("c.py", "Other")]


def test_descendants_are_ordered_by_depth_and_stop_at_cycles_and_the_depth_limit() -> (
    None
):
    chain = "class C0: ...\n" + "".join(
        f"class C{n}(C{n - 1}): ...\n" for n in range(1, MAX_DEPTH + 5)
    )
    project = MiniProject({"m.py": chain})
    found = descendants(("m.py", "C0"), project.subclasses(), project.base_of)
    assert [s.depth for s in found] == list(range(1, MAX_DEPTH + 1))
    assert found[0] == Subclass(("m.py", "C1"), 1, ("m.py", "C0"))
    assert found[2].via == ("m.py", "C2")
    cyclic = MiniProject({"m.py": "class A(B): ...\n\n\nclass B(A): ...\n"})
    both = descendants(("m.py", "A"), cyclic.subclasses(), cyclic.base_of)
    assert [s.key for s in both] == [("m.py", "B")]


def test_is_abstract_sees_protocol_abc_and_subscripted_bases() -> None:
    project = MiniProject(
        {
            "m.py": "import abc\nfrom typing import Protocol, Generic\n\n\n"
            "class A(Protocol[int]): ...\n\n\nclass B(abc.ABC): ...\n\n\n"
            "class C(metaclass=abc.ABCMeta): ...\n\n\nclass D(Generic[int]): ...\n\n\n"
            "class E: ...\n"
        }
    )
    flags = {n: is_abstract(project.records, ("m.py", n)) for n in "ABCDE"}
    # `metaclass=` is a keyword, not a base: only real bases count
    assert flags == {"A": True, "B": True, "C": False, "D": False, "E": False}


def test_public_methods_and_member_lines(demo: MiniProject) -> None:
    store = ("app/base.py", "Store")
    assert public_methods(demo.records, store) == {"save": 5, "load": 7}
    shape = ("app/base.py", "Shape")
    assert member_line(demo.records, shape, "area") == 11
    assert member_line(demo.records, shape, "missing") == 0
    private = MiniProject(
        {"m.py": "class A:\n    def _hidden(self): ...\n\n    def shown(self): ...\n"}
    )
    assert public_methods(private.records, ("m.py", "A")) == {"shown": 4}


def test_a_class_variable_counts_as_an_override() -> None:
    project = MiniProject(
        {
            "m.py": "class A:\n    mode = 1\n\n\nclass B(A):\n    mode = 2\n\n\nclass C(A): ...\n"
        }
    )
    assert member_line(project.records, ("m.py", "B"), "mode") == 6
    # the base class has a variable, not a method: the report is about methods and classes
    text = render(
        project.target("m.py:A"), project.records, project.subclasses(), project.base_of
    )
    assert "m.py:5 B(A)" in text
    assert "m.py:9 C(A)" in text


def test_structural_needs_all_names_and_skips_the_family_and_nested_classes(
    demo: MiniProject,
) -> None:
    hits = structural(demo.records, {"save", "load"}, {("app/base.py", "Store")})
    assert hits == [(("app/stores.py", "MemoryStore"), 2)]
    assert not structural(demo.records, set(), set())
    nested = MiniProject(
        {"m.py": "class Outer:\n    class Inner:\n        def go(self): ...\n"}
    )
    assert not structural(nested.records, {"go"}, set())


def test_long_lists_are_cut_with_a_count() -> None:
    many = MAX_SHOWN + 3
    text = "class Base:\n    def run(self): ...\n\n\n" + "".join(
        f"class K{n}(Base):\n    def run(self): ...\n\n\n" for n in range(many)
    )
    project = MiniProject({"m.py": text})
    classes = report(project, "m.py:Base")
    assert "[3 more]" in classes
    assert classes.count("(Base)") == MAX_SHOWN
    methods = report(project, "m.py:Base.run")
    assert "[overrides]" in methods
    inherit = "class Base:\n    def run(self): ...\n\n\n" + "".join(
        f"class K{n:02}(Base): ...\n\n\n" for n in range(many)
    )
    rest = report(MiniProject({"m.py": inherit}), "m.py:Base.run")
    assert "inherit run without overriding it: K00" in rest
    assert "and 3 more" in rest


def test_structural_fits_are_cut_with_a_count() -> None:
    count = MAX_STRUCTURAL + 2
    text = "from typing import Protocol\n\n\nclass P(Protocol):\n    def go(self): ...\n\n\n"
    text += "".join(
        f"class Impl{n}:\n    def go(self): ...\n\n\n" for n in range(count)
    )
    shown = report(MiniProject({"m.py": text}), "m.py:P")
    assert "  [2 more]" in shown
    assert shown.count("Impl") == MAX_STRUCTURAL
