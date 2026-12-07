# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Syntax helpers: definitions and variables by qualified name, structure, structural comparison."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from fachwerk_mcp.code import pyast

CONSTRUCTS = (
    Path(__file__).resolve().parent.parent
    / "fixtures"
    / "corpus"
    / "syntax"
    / "constructs.py"
)

SAMPLE = '''"""Module doc."""

LIMIT = 3


class Box:
    """A box."""

    size = 1

    def open(self) -> int:
        """Open it."""
        return 1

    class Inner:
        """Inner."""

        def deep(self) -> int:
            return 2


def helper() -> int:
    """Help."""
    return LIMIT
'''


def tree_of(text: str) -> ast.Module:
    return ast.parse(text)


@pytest.fixture(scope="module")
def constructs() -> str:
    return CONSTRUCTS.read_text(encoding="utf-8")


# short, spans, ordinals


def test_short_cuts_long_code_and_joins_lines() -> None:
    node = ast.parse("x = [1,\n 2]").body[0]
    assert pyast.short(node) == "x = [1, 2]"
    long = ast.parse("x = '" + "a" * 200 + "'").body[0]
    shown = pyast.short(long, 20)
    assert len(shown) == 20
    assert shown.endswith("...")
    assert pyast.short(None) == ""


def test_short_survives_a_node_that_cannot_be_unparsed() -> None:
    deep: ast.expr = ast.Constant(0)
    for _ in range(3000):
        deep = ast.UnaryOp(ast.USub(), deep)
    assert pyast.short(deep) == "?"


def test_node_span_includes_decorators() -> None:
    tree = tree_of("x = 1\n\n@dec\n@other\ndef f():\n    return 1\n")
    assert pyast.node_span(tree.body[1]) == (3, 6)
    assert pyast.node_span(tree.body[0]) == (1, 1)


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        ([], ([], 1)),
        (["a"], (["a"], 1)),
        (["A", "b#2"], (["A", "b"], 2)),
        (["b#0"], (["b"], 1)),
        (["b#x"], (["b"], 1)),
        (["b#-1"], (["b"], 1)),
    ],
)
def test_split_ordinal(parts: list[str], expected: tuple[list[str], int]) -> None:
    assert pyast.split_ordinal(parts) == expected


def test_split_ordinal_does_not_change_its_argument() -> None:
    parts = ["A", "b#2"]
    pyast.split_ordinal(parts)
    assert parts == ["A", "b#2"]


# find


def test_find_definition_by_qualified_name() -> None:
    tree = tree_of(SAMPLE)
    found = pyast.find_definition(tree, ["Box", "open"])
    assert isinstance(found, ast.FunctionDef)
    assert found.name == "open"
    deep = pyast.find_definition(tree, ["Box", "Inner", "deep"])
    assert deep is not None
    assert pyast.find_definition(tree, ["helper"]) is not None
    assert pyast.find_definition(tree, ["Box"]) is not None


def test_find_definition_misses_cleanly() -> None:
    tree = tree_of(SAMPLE)
    assert pyast.find_definition(tree, ["nothing"]) is None
    assert pyast.find_definition(tree, ["Box", "nothing"]) is None
    assert pyast.find_definition(tree, ["helper", "inner"]) is None  # not a class
    assert pyast.find_definition(tree, []) is None  # no name: nothing found
    assert pyast.find_definition(tree_of(""), ["x"]) is None


def test_find_definition_goes_through_if_and_try_blocks(constructs: str) -> None:
    tree = tree_of(constructs)
    first = pyast.find_definition(tree, ["limited#1"])
    second = pyast.find_definition(tree, ["limited#2"])
    assert first is not None
    assert second is not None
    assert first.lineno < second.lineno
    assert pyast.find_definition(tree, ["limited#3"]) is None


def test_properties_and_overloads_are_told_apart_by_ordinal(constructs: str) -> None:
    tree = tree_of(constructs)
    getter = pyast.find_definition(tree, ["Settings", "secret#1"])
    setter = pyast.find_definition(tree, ["Settings", "secret#2"])
    assert getter is not None
    assert setter is not None
    assert getter.lineno != setter.lineno
    assert [
        pyast.find_definition(tree, [f"convert#{n}"]) is None for n in (1, 2, 3, 4)
    ] == [
        False,
        False,
        False,
        True,
    ]


def test_async_definitions_are_found(constructs: str) -> None:
    found = pyast.find_definition(tree_of(constructs), ["fetch"])
    assert isinstance(found, ast.AsyncFunctionDef)


def test_try_blocks_are_searched_too() -> None:
    text = "try:\n    def a(): ...\nexcept E:\n    def a(): ...\nelse:\n    def b(): ...\nfinally:\n    def c(): ...\n"
    tree = tree_of(text)
    for name in ("a#2", "b", "c"):
        assert pyast.find_definition(tree, [name]) is not None
    with_block = tree_of(
        "with x:\n    def w(): ...\nfor i in y:\n    def f(): ...\nwhile z:\n    def g(): ...\n"
    )
    for name in ("w", "f", "g"):
        assert pyast.find_definition(with_block, [name]) is not None


def test_find_variable_at_module_and_class_level(constructs: str) -> None:
    tree = tree_of(constructs)
    for parts in (
        ["MODULE_LIMIT"],
        ["ANNOTATED_LIMIT"],
        ["FIRST"],
        ["SECOND"],
        ["Pair"],
        ["Settings", "limit"],
        ["Settings", "name"],
        ["Settings", "Meta", "ordering"],
        ["ConfigMap"],
    ):
        assert pyast.find_variable(tree, parts) is not None, parts
    assert pyast.find_variable(tree, ["nothing"]) is None
    assert pyast.find_variable(tree, ["Settings", "nothing"]) is None


def test_a_variable_bound_twice_is_told_apart_by_ordinal() -> None:
    tree = tree_of("x = 1\nif y:\n    x = 2\n")
    first = pyast.find_variable(tree, ["x#1"])
    second = pyast.find_variable(tree, ["x#2"])
    assert first is not None
    assert second is not None
    assert first.lineno == 1
    assert second.lineno == 3
    assert pyast.find_variable(tree, ["x#3"]) is None


def test_bound_names() -> None:
    def names(code: str) -> list[str]:
        return pyast.bound_names(ast.parse(code).body[0])

    assert names("a = b = 1") == ["a", "b"]
    assert names("a, (b, [c, *d]) = x") == ["a", "b", "c", "d"]
    assert names("x: int = 1") == ["x"]
    assert names("type X = int") == ["X"]
    assert not names("obj.attr = 1")
    assert not names("items[0] = 1")
    assert not names("import os")
    assert not pyast.bound_names(ast.Pass())


# structure


def test_structure_splits_into_units() -> None:
    units = pyast.structure(tree_of(SAMPLE))
    assert set(units) == {
        "<module>",
        "Box",
        "Box.open",
        "Box.Inner",
        "Box.Inner.deep",
        "helper",
    }


def test_a_container_is_compared_without_its_members() -> None:
    before = pyast.structure(tree_of(SAMPLE))
    after = pyast.structure(tree_of(SAMPLE.replace("return 1", "return 5")))
    assert before["Box"] == after["Box"]
    assert before["Box.open"] != after["Box.open"]


def test_the_same_name_twice_gets_a_number() -> None:
    units = pyast.structure(
        tree_of("if a:\n    def f(): ...\nelse:\n    def f(): ...\n")
    )
    assert {"f", "f#2"} <= set(units)


def test_the_structure_of_an_empty_module() -> None:
    assert list(pyast.structure(tree_of(""))) == ["<module>"]


def test_docstrings_are_compared_without_whitespace_differences() -> None:
    before = tree_of('def f():\n    """One   two\n    three."""\n')
    after = tree_of('def f():\n    """One two three."""\n')
    assert pyast.normalized_dump(before) == pyast.normalized_dump(after)
    other = tree_of('def f():\n    """One two four."""\n')
    assert pyast.normalized_dump(before) != pyast.normalized_dump(other)


def test_normalized_dump_does_not_change_the_tree() -> None:
    tree = tree_of('"""A   B."""\n')
    pyast.normalized_dump(tree)
    assert ast.get_docstring(tree, clean=False) == "A   B."


def test_head_dump_ignores_the_body() -> None:
    one = tree_of("def f(a: int) -> int:\n    return 1\n").body[0]
    two = tree_of("def f(a: int) -> int:\n    return 2\n").body[0]
    three = tree_of("def f(a: str) -> int:\n    return 1\n").body[0]
    assert isinstance(one, ast.FunctionDef)
    assert isinstance(two, ast.FunctionDef)
    assert isinstance(three, ast.FunctionDef)
    assert pyast.head_dump(one) == pyast.head_dump(two)
    assert pyast.head_dump(one) != pyast.head_dump(three)
    assert one.body[0].lineno == 2  # the node itself is unchanged


def test_head_dump_does_not_change_the_tree() -> None:
    tree = tree_of(SAMPLE)
    before = ast.dump(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.ClassDef):
            pyast.head_dump(node)
    assert ast.dump(tree) == before


def test_structure_does_not_change_the_tree_and_repeats_its_result() -> None:
    tree = tree_of(SAMPLE)
    before = ast.dump(tree)
    first = pyast.structure(tree)
    assert ast.dump(tree) == before
    assert pyast.structure(tree) == first


def test_structure_diff_gives_the_same_answer_again_for_texts_it_saw() -> None:
    after = SAMPLE.replace("return 1", "return 5")
    first = pyast.structure_diff(SAMPLE, after)
    assert pyast.structure_diff(SAMPLE, after) == first
    assert pyast.structure_diff(after, SAMPLE)[0] == first[0]


def test_the_whole_corpus_file_has_a_structure(constructs: str) -> None:
    units = pyast.structure(tree_of(constructs))
    for name in (
        "double",
        "fetch",
        "Settings",
        "Settings.secret",
        "Settings.Meta",
        "limited",
        "limited#2",
        "classify",
    ):
        assert name in units, name


# diff


def test_structure_diff_names_changed_added_removed_units() -> None:
    before = SAMPLE
    after = (
        SAMPLE.replace("return LIMIT", "return LIMIT + 1")
        + "\n\ndef extra() -> int:\n    return 0\n"
    )
    after = after.replace(
        "        return 1\n",
        "        return 1\n\n    def close(self) -> None:\n        pass\n",
    )
    changed, added, removed = pyast.structure_diff(before, after)
    assert changed == ["<module>", "Box", "helper"]
    assert added == ["Box.close", "extra"]
    assert removed == []
    assert pyast.structure_diff(before=after, after=before)[2] == ["Box.close", "extra"]


def test_structure_diff_of_equal_texts_is_empty() -> None:
    assert pyast.structure_diff(SAMPLE, SAMPLE) == ([], [], [])
    assert pyast.structure_diff("", "") == ([], [], [])


def test_comments_and_blank_lines_are_no_structural_change() -> None:
    assert pyast.structure_diff("x = 1\n", "# note\n\n\nx = 1  # trailing\n") == (
        [],
        [],
        [],
    )


def test_structure_diff_raises_a_syntax_error() -> None:
    with pytest.raises(SyntaxError):
        pyast.structure_diff("x = 1\n", "def broken(:\n")
    with pytest.raises(SyntaxError):
        pyast.structure_diff("def broken(:\n", "x = 1\n")


def test_crlf_text_has_the_same_structure() -> None:
    assert pyast.structure_diff(SAMPLE, SAMPLE.replace("\n", "\r\n")) == ([], [], [])


def test_parent_unit() -> None:
    assert pyast.parent_unit("helper") == "<module>"
    assert pyast.parent_unit("Box.open") == "Box"
    assert pyast.parent_unit("A.B.c") == "A.B"


def test_changes_inside_the_replaced_definition_are_expected() -> None:
    diff = pyast.structure_diff(SAMPLE, SAMPLE.replace("return LIMIT", "return 0"))
    assert pyast.unexpected_changes(("subtree", "helper"), diff) == []
    assert pyast.unexpected_changes(("subtree", "Box.open"), diff) == ["changed helper"]


def test_a_change_elsewhere_is_unexpected_for_a_class_replacement() -> None:
    diff = pyast.structure_diff(SAMPLE, SAMPLE.replace("return 1", "return 7"))
    assert pyast.unexpected_changes(("subtree", "Box"), diff) == []
    assert pyast.unexpected_changes(("subtree", "helper"), diff) == ["changed Box.open"]


def test_a_rename_is_allowed_inside_the_parent() -> None:
    after = SAMPLE.replace("def helper", "def renamed")
    diff = pyast.structure_diff(SAMPLE, after)
    assert pyast.unexpected_changes(("subtree", "helper"), diff) == []


def test_inserting_into_a_container() -> None:
    after = SAMPLE.replace(
        "        return 1\n",
        "        return 1\n\n    def close(self) -> None:\n        pass\n",
    )
    diff = pyast.structure_diff(SAMPLE, after)
    assert diff[1] == ["Box.close"]
    assert pyast.unexpected_changes(("container", "Box"), diff) == []
    assert pyast.unexpected_changes(("container", "helper"), diff) == [
        "changed Box",
        "added Box.close",
    ]


def test_new_module_code_is_expected_for_the_module_container() -> None:
    diff = pyast.structure_diff(
        SAMPLE, SAMPLE + "\n\ndef extra() -> int:\n    return 0\n"
    )
    assert pyast.unexpected_changes(("container", "<module>"), diff) == []
    removal = pyast.structure_diff(
        SAMPLE, SAMPLE.split("\n\n\ndef helper", maxsplit=1)[0] + "\n"
    )
    assert pyast.unexpected_changes(("container", "<module>"), removal) == [
        "removed helper"
    ]


def test_several_places_are_expected_when_one_definition_accounts_for_each_change() -> (
    None
):
    diff = pyast.structure_diff(
        SAMPLE,
        SAMPLE.replace("return LIMIT", "return 0").replace("return 1", "return 9"),
    )
    assert pyast.unexpected_changes(("subtrees", "helper\nBox.open"), diff) == []
    assert pyast.unexpected_changes(("subtrees", "helper\nhelper"), diff) == [
        "changed Box.open"
    ]


def test_structure_summary() -> None:
    assert pyast.structure_summary(([], [], [])) == ""
    assert (
        pyast.structure_summary((["a"], ["b"], ["c"]))
        == "changed: a; added: b; removed: c"
    )


def test_structure_summary_hides_a_container_whose_members_came_or_went() -> None:
    assert pyast.structure_summary((["Box"], ["Box.close"], [])) == "added: Box.close"


def test_structure_summary_is_cut_after_eight_units() -> None:
    items = [f"u{n}" for n in range(12)]
    summary = pyast.structure_summary((items, [], []))
    assert summary == "changed: " + ", ".join(items[:8]) + " …"


# lines, names


def test_name_positions_find_code_occurrences_only() -> None:
    text = "def foo(foo_arg, foo=1):\n    # foo in a comment\n    s = 'foo'\n    return foo + obj.foo\n"
    assert pyast.name_positions(text, "foo") == [(0, 4), (0, 17), (3, 11), (3, 21)]


def test_name_positions_of_classes_imports_and_keywords() -> None:
    text = "from m import foo\nimport foo as bar\nclass foo: ...\nx = call(foo=1)\nasync def foo(): ...\n"
    assert pyast.name_positions(text, "foo") == [(0, 14), (2, 6), (3, 9), (4, 10)]


def test_name_positions_use_character_columns_for_unicode() -> None:
    text = "s = 'äöü☃'; name = 1\n"
    assert pyast.name_positions(text, "name") == [(0, 12)]
    attribute = "t = 'äö'; obj.name\n"
    assert pyast.name_positions(attribute, "name") == [(0, 14)]


def test_name_positions_of_nothing_and_empty_text() -> None:
    assert pyast.name_positions("x = 1\n", "y") == []
    assert pyast.name_positions("", "y") == []


def test_name_positions_raise_a_syntax_error() -> None:
    with pytest.raises(SyntaxError):
        pyast.name_positions("def broken(:\n", "x")


def test_name_positions_with_crlf() -> None:
    assert pyast.name_positions("a = 1\r\nfoo = a\r\n", "foo") == [(1, 0)]


def test_constant_docstrings() -> None:
    tree = tree_of(
        '"""Mod."""\n\ndef f():\n    """Fun."""\n\nclass C:\n    "Cls"\n\nx = 1\n"loose"\n'
    )
    found = pyast.constant_docstrings(tree)
    assert len(found) == 3
    loose = tree.body[-1]
    assert isinstance(loose, ast.Expr)
    assert id(loose.value) not in found


def test_constant_docstrings_of_an_empty_tree() -> None:
    assert pyast.constant_docstrings(tree_of("")) == set()


def test_as_record() -> None:
    assert pyast.as_record({"a": 1}) == {"a": 1}
    assert not pyast.as_record([1])
    assert not pyast.as_record(None)
    assert not pyast.as_record("x")


def test_child_bodies() -> None:
    assert pyast.child_bodies(ast.parse("x = 1").body[0]) == []
    if_node = ast.parse("if a:\n    pass\nelse:\n    pass\n").body[0]
    assert len(pyast.child_bodies(if_node)) == 2
    try_node = ast.parse(
        "try:\n    pass\nexcept E:\n    pass\nfinally:\n    pass\n"
    ).body[0]
    assert len(pyast.child_bodies(try_node)) == 4
    star = ast.parse("try:\n    pass\nexcept* E:\n    pass\n").body[0]
    assert len(pyast.child_bodies(star)) == 4


@pytest.mark.parametrize(
    ("expect", "sentence"),
    [
        (("subtree", "A.f"), " The edit covers the definition A.f."),
        (
            ("container", "A"),
            " The edit covers A itself, not the other definitions in it.",
        ),
        (
            ("container", "<module>"),
            " The edit covers the module level, not the other definitions in it.",
        ),
        (("subtrees", "A.f\nA.g"), " The edit covers A.f, A.g."),
    ],
)
def test_the_meant_part_is_named(expect: tuple[str, str], sentence: str) -> None:
    assert pyast.meant_text(expect) == sentence
