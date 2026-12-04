# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Name patterns of `find_symbol` and the pages of `outline`, on the records of the index."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.index import Index, analyse_source
from fachwerk_mcp.code.search import (
    children_of,
    count_dependencies,
    match_symbols,
    outline_rows,
    page,
    parse_kinds,
    parse_pattern,
    parse_span,
    source_lines,
    split_scope,
    split_tests,
    symbol_line,
)
from tests.support.sources import HELPER_RETURN, SAMPLE_MODULE_HEAD

if TYPE_CHECKING:
    from pathlib import Path

SAMPLE = SAMPLE_MODULE_HEAD + HELPER_RETURN


@pytest.fixture
def index(tmp_path: Path) -> Index:
    (tmp_path / "sample.py").write_text(SAMPLE, encoding="utf-8")
    built = Index(tmp_path)
    built.build()
    return built


def find(
    index: Index,
    text: str,
    *,
    kind: str = "",
    substring: bool = True,
    tests: tuple[str, ...] = (),
) -> list[str]:
    """Return the rows `find_symbol` would show for a pattern."""
    hits = match_symbols(
        index.symbols(variables=True),
        parse_pattern(text),
        kinds=parse_kinds(kind),
        substring=substring,
        is_test=lambda rel: rel in tests,
    )
    return [symbol_line(rel, sym) for _rank, rel, sym in hits]


def test_suffix_absolute_and_slash_patterns(index: Index) -> None:
    assert any("Box.grow" in row for row in find(index, "Box/grow"))
    assert not any("Crate.grow" in row for row in find(index, "Box.grow"))
    assert any("Crate.grow" in row for row in find(index, "grow"))
    assert any("function helper" in row for row in find(index, "/helper"))
    assert find(index, "/grow") == []
    assert any("method Box.grow" in row for row in find(index, "/Box/grow"))


def test_the_row_of_a_symbol(index: Index) -> None:
    assert find(index, "/Box", kind="class") == ["sample.py:12-27 class Box  # A box."]
    assert find(index, "/helper") == ["sample.py:43-44 function helper(cursor, items)"]


def test_overloads_by_ordinal(index: Index) -> None:
    first = find(index, "put#1")
    second = find(index, "put[1]")
    assert len(first) == 1
    assert len(second) == 1
    assert first != second
    assert len(find(index, "put")) == 3
    assert len(find(index, "put#3")) == 1
    assert find(index, "put#4") == []


def test_kinds_include_and_exclude(index: Index) -> None:
    assert any("class Box" in row for row in find(index, "Box", kind="class"))
    assert not any("variable" in row for row in find(index, "Box", kind="!variable"))
    assert any("variable LIMIT" in row for row in find(index, "LIMIT"))
    assert any("type Pair" in row for row in find(index, "Pair", kind="type"))
    with pytest.raises(ValueError, match="Unknown kind “module”"):
        parse_kinds("module")


def test_substring_matching(index: Index) -> None:
    assert any("Crate" in row for row in find(index, "rat"))
    assert find(index, "rat", substring=False) == []
    assert not any(
        "variable" in row for row in find(index, "IMI")
    ), "a substring does not list variables"
    assert any("variable LIMIT" in row for row in find(index, "IMI", kind="variable"))


def test_tests_rank_after_the_code(tmp_path: Path) -> None:
    (tmp_path / "a_code.py").write_text("def thing():\n    pass\n", encoding="utf-8")
    (tmp_path / "test_a.py").write_text("def thing():\n    pass\n", encoding="utf-8")
    built = Index(tmp_path)
    built.build()
    rows = find(built, "thing", tests=("test_a.py",))
    assert [row.split(":")[0] for row in rows] == ["a_code.py", "test_a.py"]


def test_the_parsers() -> None:
    assert parse_pattern("A/b").parts == ("A", "b")
    assert parse_pattern("A.b").parts == ("A", "b")
    assert parse_pattern("/A").absolute
    assert parse_pattern("x#2").ordinal == 2
    assert parse_pattern("x[1]").ordinal == 2
    assert parse_kinds("class,!variable") == ({"class"}, {"variable"})
    assert parse_kinds("-type method") == ({"method"}, {"type"})
    assert parse_kinds("") == (set(), set())
    assert parse_span("10-20") == (10, 20)
    assert parse_span("10-") == (10, 0)
    assert parse_span("-20") == (0, 20)
    assert parse_span("Box") is None
    assert parse_span("-") is None
    assert split_scope("pkg/mod.py:Box") == ("pkg/mod.py", "Box")
    assert split_scope("pkg/mod.py:100-300") == ("pkg/mod.py", "100-300")
    assert split_scope(" pkg/mod.py ") == ("pkg/mod.py", "")


def test_children_down_to_a_depth(index: Index) -> None:
    record = index.files["sample.py"]
    box = next(s for s in record["symbols"] if s["q"] == "Box")
    names = [s["q"] for s in children_of(record, box, 1)]
    assert names == ["Box.size", "Box.label", "Box.grow", "Box.width", "Box.width"]


def test_depth_scope_and_variables_of_an_outline(index: Index) -> None:
    record = index.files["sample.py"]
    top = "\n".join(text for _line, text in outline_rows(record, depth=0))
    assert "class Box" in top
    assert "method grow" not in top
    assert "Variables: LIMIT (L6)" in top
    full = "\n".join(text for _line, text in outline_rows(record))
    assert "method grow" in full
    assert "Variables: size (L15), label (L16)" in full
    only_box = "\n".join(text for _line, text in outline_rows(record, scope="Box"))
    assert "method grow" in only_box
    assert "Crate" not in only_box
    assert not outline_rows(record, scope="Nope")
    window = "\n".join(text for _line, text in outline_rows(record, first=43))
    assert "helper" in window
    assert "Box" not in window


def test_a_long_container_of_variables_is_cut_with_a_count() -> None:
    record = analyse_source("".join(f"V{n} = {n}\n" for n in range(20)), "m.py")
    (row,) = [text for _line, text in outline_rows(record)]
    assert row.startswith("Variables: V0 (L1), V1 (L2)")
    assert row.endswith("and 8 more")


def test_a_long_outline_continues_where_it_stopped(tmp_path: Path) -> None:
    body = "\n".join(
        f"def f{i}(a: int, b: int) -> int:\n    return a + b + {i}\n"
        for i in range(120)
    )
    (tmp_path / "big.py").write_text(body, encoding="utf-8")
    built = Index(tmp_path)
    built.build()
    record = built.files["big.py"]
    names: set[str] = set()
    pages = 0
    first = 0
    while True:
        text = page(outline_rows(record, first=first), [], "big.py", 1500)
        pages += 1
        names |= {
            line.split()[2].split("(")[0]
            for line in text.splitlines()
            if line.startswith("L")
        }
        match = re.search(r"Continue with outline big\.py:(\d+)-", text)
        assert len(text) <= 1500
        if match is None:
            break
        assert int(match.group(1)) > first
        first = int(match.group(1))
        assert pages < 50
    assert names == {f"f{i}" for i in range(120)}
    assert pages > 3


def test_a_short_outline_has_no_continuation_note() -> None:
    rows = [(1, "L1-2 function f()"), (4, "L4-5 function g()")]
    assert (
        page(rows, ["head"], "m.py", 1500)
        == "head\nL1-2 function f()\nL4-5 function g()"
    )


def test_the_first_row_is_always_shown() -> None:
    rows = [(1, "x" * 400), (2, "y")]
    text = page(rows, [], "m.py", 100)
    assert text.splitlines()[0] == "x" * 400
    assert "cut off after 1 of 2 rows, 1 more" in text


def test_lines_are_counted_like_the_syntax_tree_does() -> None:
    separator = chr(0x2028)  # str.splitlines breaks here, ast does not
    lines = source_lines(f'A = "one{separator}two"\nB = 2\nC = 3\n')
    assert lines[2] == "C = 3"
    assert len(lines) == 3
    assert source_lines("a\r\nb\rc\n") == ["a", "b", "c"]
    assert source_lines("") == []
    assert source_lines("a\n\n") == ["a", ""]


def test_test_files_are_counted_by_name_and_the_rest_is_named() -> None:
    named, other = split_tests(
        [
            "tests/test_a.py",
            "tests/b_test.py",
            "tests/__init__.py",
            "tests/helpers.py",
            "tests.py",
            "conftest.py",
        ]
    )
    assert named == ["tests/test_a.py", "tests/b_test.py", "tests.py", "conftest.py"]
    assert other == 2


def test_dynamic_dependencies_are_counted_from_their_files(tmp_path: Path) -> None:
    (tmp_path / "requirements.in").write_text(
        "# tools\nrich>=13\n\nclick\n-r other.in\nattrs  # comment\n", encoding="utf-8"
    )
    hatch = {
        "project": {"dynamic": ["dependencies"]},
        "tool": {
            "hatch": {
                "metadata": {
                    "hooks": {"requirements_txt": {"files": ["requirements.in"]}}
                }
            }
        },
    }
    assert (
        count_dependencies(tmp_path, hatch)
        == "3 dependencies (dynamic from requirements.in)"
    )
    setuptools = {
        "project": {"dynamic": ["dependencies"]},
        "tool": {"setuptools": {"dynamic": {"dependencies": {"file": ["gone.txt"]}}}},
    }
    assert (
        count_dependencies(tmp_path, setuptools)
        == "0 dependencies (dynamic from gone.txt missing)"
    )
    assert (
        count_dependencies(tmp_path, {"project": {"dependencies": ["a", "b"]}})
        == "2 dependencies"
    )
    assert count_dependencies(tmp_path, {}) == "0 dependencies"
    plugin = {"project": {"dynamic": ["dependencies"]}}
    assert (
        count_dependencies(tmp_path, plugin)
        == "dependencies dynamic (source not recognized)"
    )
