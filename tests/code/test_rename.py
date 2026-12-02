# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Renaming one definition by the syntax: only the places that belong to it change; strings and comments never do."""

from __future__ import annotations

import ast

import pytest

from fachwerk_mcp.code.refs import LIKELY, MAYBE, SURE
from fachwerk_mcp.code.rename import (
    Place,
    apply_places,
    class_node,
    definition_places,
    node_places,
    refs_to_notes,
    scan_places,
    split_by_sureness,
)
from tests.code.miniproject import MiniProject

SHAPES = '''"""Shapes."""


class Shape:
    """A shape."""

    def __init__(self, name: str) -> None:
        """Keep the name."""
        self.name = name

    def area(self) -> float:
        """Return the area."""
        return 0.0

    def describe(self) -> str:
        """Return a text."""
        return f"{self.name}: {self.area()}"


class Square(Shape):
    """A square."""

    def area(self) -> float:
        """Return the area of the square."""
        return 4.0

    def twice(self) -> float:
        """Return the double area."""
        return super().area() + self.area()


class Other:
    """Not a shape, but it has an area too."""

    def area(self) -> float:
        """Return something."""
        return 1.0
'''

USE = '''"""Uses."""

from shapes import Other, Shape, Square
from shapes import Shape as Form


def total(items: list[Shape]) -> float:
    """Add up the areas."""
    total = 0.0
    for item in items:
        total += item.area()
    return total


def make() -> Square:
    """Make one."""
    return Square("s")


def other_area() -> float:
    """Ask the other one."""
    return Other().area()


def alias(form: Form) -> str:
    """Use the alias."""
    return form.describe()
'''

HELPERS = '''"""Helpers."""

LIMIT = 10


def clamp(value: int, limit: int = LIMIT) -> int:
    """Cut a value."""
    return min(value, limit)


def uses_local() -> int:
    """Has a local of the same name."""
    clamp = 3
    return clamp + LIMIT
'''

USE_HELPERS = '''"""Use the helpers."""

import helpers
from helpers import LIMIT, clamp
from helpers import clamp as cut


def run() -> int:
    """Use them."""
    return clamp(5) + cut(6) + helpers.clamp(7) + LIMIT + helpers.LIMIT
'''

SAMPLE = {
    "shapes.py": SHAPES,
    "use.py": USE,
    "helpers.py": HELPERS,
    "use_helpers.py": USE_HELPERS,
}


def plan(
    project: MiniProject, spec: str
) -> tuple[list[Place], list[Place], dict[str, str]]:
    """Return (places to change, places left alone) for a definition, like the toolbox does it, and the files."""
    target = project.target(spec)
    family = project.family(target)
    project.resolver.family = family
    places: list[Place] = []
    for rel, tree in sorted(project.trees.items()):
        places.extend(scan_places(rel, tree, target, project.resolver))
    for rel, owner in sorted(family) or [(target.rel, "")]:
        places.extend(
            definition_places(
                rel,
                project.trees[rel],
                owner,
                target.name,
                project.files[rel].split("\n"),
            )
        )
    defined = sum(
        1
        for record in project.records.values()
        for symbol in record["symbols"]
        if symbol["n"] == target.name
    )
    change, leave = split_by_sureness(places, unique=defined == 1)
    return change, leave, project.files


def rename(project: MiniProject, spec: str, new: str) -> dict[str, str]:
    """Return all files after the rename of one definition."""
    change, _leave, files = plan(project, spec)
    name = project.target(spec).name
    result = dict(files)
    for rel in sorted({p.rel for p in change}):
        result[rel], _count = apply_places(
            files[rel], [p for p in change if p.rel == rel], name, new
        )
        ast.parse(result[rel])  # a rename never breaks the syntax
    return result


@pytest.fixture
def sample() -> MiniProject:
    return MiniProject(SAMPLE)


def test_a_method_changes_in_its_family_but_not_in_an_unrelated_class(
    sample: MiniProject,
) -> None:
    files = rename(sample, "shapes.py:Shape.area", "surface")
    shapes = files["shapes.py"]
    assert shapes.count("surface") == 5  # 3 definitions of the family, self and super
    assert "super().surface()" in shapes
    assert "def area" in shapes.split("class Other")[1]


def test_a_use_with_an_unknown_receiver_stays_when_the_name_is_defined_twice(
    sample: MiniProject,
) -> None:
    change, leave, _files = plan(sample, "shapes.py:Shape.area")
    assert {(p.rel, p.line) for p in leave} == {("use.py", 11), ("use.py", 22)}
    assert all(p.how == MAYBE for p in leave)
    assert not any(p.rel == "use.py" for p in change)


def test_a_use_with_an_unknown_receiver_changes_when_the_name_is_defined_once(
    sample: MiniProject,
) -> None:
    change, leave, _files = plan(sample, "shapes.py:Shape.describe")
    assert not leave
    likely = [p for p in change if p.rel == "use.py"]
    assert [(p.line, p.how, p.note) for p in likely] == [(27, LIKELY, "form")]
    assert "form.text()" in rename(sample, "shapes.py:Shape.describe", "text")["use.py"]


def test_an_attribute_is_renamed_but_not_the_parameter_on_the_same_line(
    sample: MiniProject,
) -> None:
    shapes = rename(sample, "shapes.py:Shape.name", "label")["shapes.py"]
    assert "self.label = name" in shapes
    assert "def __init__(self, name: str)" in shapes
    assert 'f"{self.label}: {self.area()}"' in shapes


def test_a_module_function_in_all_its_spellings_but_not_a_local_variable(
    sample: MiniProject,
) -> None:
    files = rename(sample, "helpers.py:clamp", "limit_to")
    assert "def limit_to(" in files["helpers.py"]
    assert "    clamp = 3\n    return clamp + LIMIT" in files["helpers.py"]
    use = files["use_helpers.py"]
    assert "from helpers import LIMIT, limit_to\n" in use
    assert "from helpers import limit_to as cut\n" in use
    assert "limit_to(5) + cut(6) + helpers.limit_to(7)" in use


def test_a_module_variable_is_renamed_with_its_uses(sample: MiniProject) -> None:
    files = rename(sample, "helpers.py:LIMIT", "MAXIMUM")
    assert "LIMIT" not in files["helpers.py"]
    assert "LIMIT" not in files["use_helpers.py"]
    assert "helpers.MAXIMUM" in files["use_helpers.py"]
    assert "limit: int = MAXIMUM" in files["helpers.py"]


def test_a_class_is_renamed_with_its_imports_aliases_and_bases(
    sample: MiniProject,
) -> None:
    files = rename(sample, "shapes.py:Shape", "Form2")
    assert "class Form2:" in files["shapes.py"]
    assert "class Square(Form2):" in files["shapes.py"]
    assert "from shapes import Other, Form2, Square\n" in files["use.py"]
    assert "from shapes import Form2 as Form\n" in files["use.py"]
    assert "items: list[Form2]" in files["use.py"]
    assert "form: Form)" in files["use.py"]  # the alias keeps its name


def test_a_rename_leaves_text_alone_that_is_not_the_old_name() -> None:
    text = "x = 1\n"
    new, count = apply_places(text, [Place("m.py", 1, 0, SURE)], "y", "z")
    assert (new, count) == (text, 0)


# Edge cases: strings, comments, scopes, modules, unicode


def test_strings_and_comments_are_not_renamed() -> None:
    text = (
        "def probe():\n"
        '    """Call probe() to probe."""\n'
        "    return 'probe'\n"
        "\n\n"
        "# probe is nice\n"
        "x = probe()  # probe\n"
        'y = "probe"\n'
    )
    project = MiniProject({"m.py": text})
    result = rename(project, "m.py:probe", "sample")["m.py"]
    assert result == text.replace("def probe", "def sample").replace(
        "x = probe()", "x = sample()"
    )


def test_a_local_variable_in_a_nested_scope_is_not_renamed() -> None:
    text = (
        "def probe():\n    return 1\n\n\n"
        "def outer():\n    probe = 2\n\n    def inner():\n        return probe\n\n    return inner\n\n\n"
        "def free():\n    return probe()\n"
    )
    result = rename(MiniProject({"m.py": text}), "m.py:probe", "sample")["m.py"]
    assert "def sample():" in result
    assert "    probe = 2" in result
    assert "        return probe\n" in result
    assert "return sample()" in result


def test_the_same_name_in_two_modules_is_renamed_only_where_it_belongs() -> None:
    project = MiniProject(
        {
            "a.py": "def helper():\n    return 1\n",
            "b.py": "def helper():\n    return 2\n",
            "use_a.py": "from a import helper\n\nx = helper()\n",
            "use_b.py": "import b\nfrom a import helper as h\n\ny = b.helper() + h()\n",
        }
    )
    files = rename(project, "a.py:helper", "assist")
    assert "def assist()" in files["a.py"]
    assert "def helper()" in files["b.py"]
    assert "from a import assist\n\nx = assist()" in files["use_a.py"]
    assert files["use_b.py"] == (
        "import b\nfrom a import assist as h\n\ny = b.helper() + h()\n"
    )
    assert rename(project, "b.py:helper", "assist")["use_b.py"].count("assist") == 1


def test_an_attribute_of_another_object_with_the_name_of_a_function_stays() -> None:
    project = MiniProject(
        {
            "m.py": "def probe():\n    return 1\n",
            "n.py": "import m\n\n\ndef f(obj):\n    return obj.probe + m.probe()\n",
        }
    )
    files = rename(project, "m.py:probe", "sample")
    assert files["n.py"].endswith("return obj.probe + m.sample()\n")


def test_unicode_identifiers_and_text_before_the_name_use_byte_columns() -> None:
    text = (
        "def größe():\n    return 1\n\n\n"
        'äöü = "ßß"; wert = größe()\n'
        "class Fläche:\n    def inhalt(self):\n        return größe() + self.inhalt()\n"
    )
    project = MiniProject({"m.py": text})
    result = rename(project, "m.py:größe", "umfang")["m.py"]
    assert result == text.replace("größe", "umfang")
    members = rename(project, "m.py:Fläche.inhalt", "wert2")["m.py"]
    assert "def wert2(self)" in members
    assert "self.wert2()" in members
    assert "größe()" in members


def test_a_unicode_attribute_after_a_wide_character_on_the_line() -> None:
    text = (
        "class A:\n    def größe(self):\n        return 1\n\n\n"
        'def f(a: A):\n    return "ä" + str(A().größe())\n'
    )
    result = rename(MiniProject({"m.py": text}), "m.py:A.größe", "umfang")["m.py"]
    assert result.endswith("str(A().umfang())\n")
    assert "def umfang(self)" in result


def test_a_property_setter_is_renamed_with_its_getter() -> None:
    text = (
        "class A:\n"
        "    @property\n"
        "    def value(self):\n"
        "        return 1\n"
        "\n"
        "    @value.setter\n"
        "    def value(self, new):\n"
        "        pass\n"
    )
    result = rename(MiniProject({"m.py": text}), "m.py:A.value", "amount")["m.py"]
    assert result.count("amount") == 3
    assert "@amount.setter" in result
    assert "value" not in result.replace(
        "def amount(self, new)", ""
    )  # only the new name stays


def test_a_multi_line_attribute_chain_is_renamed_at_the_name() -> None:
    text = (
        "class A:\n    def run(self):\n        return 1\n\n    def go(self):\n"
        "        return (\n            self\n            .run()\n        )\n"
    )
    result = rename(MiniProject({"m.py": text}), "m.py:A.run", "walk")["m.py"]
    assert "            .walk()\n" in result
    assert "def walk(self)" in result


# The building blocks


def test_node_places_of_the_kinds_of_nodes() -> None:
    tree = ast.parse("from m import a, b as c\nx.name\nname\nfoo(1)\n")
    imp, attribute, name, call = (node for node in tree.body)
    assert isinstance(imp, ast.ImportFrom)
    assert node_places(imp, "b") == [(1, 17)]
    assert isinstance(attribute, ast.Expr)
    assert node_places(attribute.value, "name") == [(2, 2)]
    assert isinstance(name, ast.Expr)
    assert node_places(name.value, "name") == [(3, 0)]
    assert isinstance(call, ast.Expr)
    assert node_places(call, "foo") == []


def test_class_node_follows_a_qualified_name() -> None:
    tree = ast.parse("class A:\n    class B:\n        x = 1\n\n\ndef f(): ...\n")
    found = class_node(tree, "A.B")
    assert found is not None
    assert found.name == "B"
    assert class_node(tree, "A.C") is None
    assert class_node(tree, "f") is None


def test_definition_places_finds_what_a_new_name_would_clash_with() -> None:
    text = (
        "VALUE = 1\nTYPED: int = 2\n\n\ndef func(): ...\n\n\n"
        "class Box:\n    size = 1\n    other: int = 2\n\n    def get(self): ...\n"
    )
    tree = ast.parse(text)
    lines = text.split("\n")

    def where(owner: str, name: str) -> list[tuple[int, int]]:
        return [
            (p.line, p.col) for p in definition_places("m.py", tree, owner, name, lines)
        ]

    assert where("", "VALUE") == [(1, 0)]
    assert where("", "TYPED") == [(2, 0)]
    assert where("", "func") == [(5, 4)]
    assert where("", "Box") == [(8, 6)]
    assert where("Box", "size") == [(9, 4)]
    assert where("Box", "other") == [(10, 4)]
    assert where("Box", "get") == [(12, 8)]
    assert where("Box", "missing") == []
    assert where("Nope", "get") == []
    assert where("", "size") == []  # a class attribute is no module name


def test_apply_places_replaces_from_the_end_and_checks_the_text() -> None:
    places = [
        Place("m.py", 1, 0, SURE),
        Place("m.py", 1, 3, SURE),
        Place("m.py", 2, 1, SURE),
    ]
    new, count = apply_places("ab ab\nxab\n", places, "ab", "c")
    assert (new, count) == ("c c\nxc\n", 3)
    # a place whose text is not the old name is skipped
    new, count = apply_places("ab ab\n", [Place("m.py", 1, 1, SURE)], "ab", "c")
    assert (new, count) == ("ab ab\n", 0)
    # the same place twice counts once
    new, count = apply_places("ab\n", [places[0], places[0]], "ab", "longer")
    assert (new, count) == ("longer\n", 1)


def test_split_by_sureness() -> None:
    sure = Place("m.py", 1, 0, SURE)
    definition = Place("m.py", 2, 0, "Definition")
    maybe = Place("m.py", 3, 0, MAYBE, "obj")
    change, leave = split_by_sureness([sure, definition, maybe], unique=False)
    assert change == [sure, definition]
    assert leave == [maybe]
    change, leave = split_by_sureness([sure, maybe], unique=True)
    assert change == [sure, Place("m.py", 3, 0, LIKELY, "obj")]
    assert not leave


def test_refs_to_notes_shows_the_line_and_the_receiver() -> None:
    places = [
        Place("a.py", 2, 0, MAYBE, "thing"),
        Place("a.py", 9, 0, MAYBE),
        Place("gone.py", 1, 0, MAYBE),
    ]
    rows = refs_to_notes(places, {"a.py": ["x", "    thing.run()  ", "y"]})
    assert rows == ["a.py:2  thing.run()  [receiver: thing]", "a.py:9  ", "gone.py:1  "]
    assert len(refs_to_notes(places * 5, {}, limit=4)) == 4
    long_line = "x" * 200
    assert refs_to_notes([Place("a.py", 1, 0, MAYBE)], {"a.py": [long_line]}) == [
        f"a.py:1  {'x' * 90}"
    ]
