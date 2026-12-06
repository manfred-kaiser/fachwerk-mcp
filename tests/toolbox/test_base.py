# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`ToolboxBase`: construction, the tools on offer, the symbol lookups and the shared bookkeeping."""

# pylint: disable=protected-access  # the tests call the lookups the topic mixins build on

from __future__ import annotations

import sys
from typing import TYPE_CHECKING
from unittest import mock

import pytest

from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox import FileAccess, Toolbox, ToolError
from fachwerk_mcp.code.toolbox.base import MODULE_LEVEL, ToolboxBase
from fachwerk_mcp.code.toolbox.constants import (
    LINE_TOOLS,
    LSP_TOOLS,
    MAX_HISTORY,
    WRITE_TOOLS,
)
from fachwerk_mcp.code.toolbox.plans import Change
from fachwerk_mcp.lsp.hub import LspHub

if TYPE_CHECKING:
    from pathlib import Path

SOURCES = {
    "pkg/__init__.py": "",
    "pkg/base.py": (
        "class Base:\n"  # 1
        "    limit = 3\n"  # 2
        "\n"
        "    def run(self):\n"  # 4
        "        return 1\n"  # 5
        "\n"
        "    def stop(self):\n"  # 7
        "        return 0\n"  # 8
        "\n"
        "\n"
        "class Mid(Base):\n"  # 11
        "    def run(self):\n"  # 12
        "        return 2\n"  # 13
        "\n"
        "\n"
        "class Other:\n"  # 16
        "    def run(self):\n"  # 17
        "        return 3\n"  # 18
    ),
    "pkg/leaf.py": (
        "from dataclasses import dataclass\n"  # 1
        "\n"
        "from pkg.base import Mid\n"  # 3
        "\n"
        "\n"
        "class Leaf(Mid):\n"  # 6
        "    def own(self):\n"  # 7
        "        return 4\n"  # 8
        "\n"
        "\n"
        "@dataclass\n"
        "class Data:\n"  # 12
        "    value: int = 0\n"  # 13
        "\n"
        "    def __post_init__(self):\n"  # 15
        "        self.value += 1\n"  # 16
        "\n"
        "\n"
        "@dataclass\n"
        "class Plain:\n"  # 20
        "    value: int = 0\n"  # 21
        "\n"
        "\n"
        "TOP = 1\n"  # 24
    ),
    "pkg/util.py": (
        "def helper():\n"  # 1
        "    return 1\n"  # 2
        "\n"
        "\n"
        "def helper():\n"  # 5
        "    return 2\n"  # 6
    ),
    "tests/test_util.py": (
        "def helper():\n"  # 1
        "    return 0\n"  # 2
    ),
    "docs/notes.txt": "plain text\n",
}


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    """Build a toolbox on a small project with a class hierarchy."""
    root = tmp_path / "proj"
    for rel, text in SOURCES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    index = Index(root)
    index.build()
    return Toolbox.create(FileAccess(root), index, python=sys.executable)


# -- construction
def test_create_builds_the_gate_and_takes_the_given_interpreter(box: Toolbox) -> None:
    assert isinstance(box, ToolboxBase)
    assert isinstance(box.gate, CodeGate)
    assert box.python == sys.executable
    assert box.root == box.files.root
    assert box.can_write
    assert not box.line_tools
    assert box.version == 0
    assert (box.notes, box.reads, box.changes, box.history) == ([], {}, [], [])
    assert box.lsp is None


def test_an_interpreter_is_detected_when_none_is_given(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACHWERK_MCP_PYTHON", sys.executable)
    detected = Toolbox(box.files, box.index, box.gate)
    assert detected.python == sys.executable
    created = Toolbox.create(box.files, box.index)
    assert created.python == sys.executable


def test_the_interpreter_of_the_project_comes_from_the_given_configuration(
    box: Toolbox, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FACHWERK_MCP_PYTHON", raising=False)
    config = tmp_path / "config.toml"
    config.write_text(
        f'[projects."{box.root}"]\npython = "{sys.executable}"\n', encoding="utf-8"
    )
    created = Toolbox.create(box.files, box.index, config_file=config)
    assert created.python == sys.executable


def test_the_constructor_takes_a_gate_of_its_own(box: Toolbox) -> None:
    gate = CodeGate.from_config(box.root, None)
    other = Toolbox(box.files, box.index, gate=gate, python=sys.executable)
    assert other.gate is gate


def test_two_toolboxes_do_not_share_their_state(box: Toolbox) -> None:
    other = Toolbox(box.files, box.index, box.gate, python=sys.executable)
    box.notes.append("x")
    box._push_history([("a.py", None, "x")])
    box.changes.append(Change("a.py", None, "x"))
    assert not other.notes
    assert not other.history
    assert not other.changes


# -- the tools on offer
def test_a_read_only_toolbox_offers_the_reading_tools(box: Toolbox) -> None:
    names = box.tool_names(write=False)
    assert names[0] == "project_overview"
    assert {
        "find_symbol",
        "read_symbol",
        "grep",
        "note",
        "check",
        "check_changed",
    } <= set(names)
    assert not set(names) & set(WRITE_TOOLS)
    assert not set(names) & set(LSP_TOOLS)
    assert not any("django" in name for name in names)


def test_write_adds_the_write_tools(box: Toolbox) -> None:
    names = box.tool_names(write=True)
    assert set(WRITE_TOOLS) - set(LINE_TOOLS) <= set(names)
    assert not set(LINE_TOOLS) & set(names)
    assert names[-1] in WRITE_TOOLS
    box.line_tools = True
    assert set(LINE_TOOLS) <= set(box.tool_names(write=True))
    assert not set(LINE_TOOLS) & set(box.tool_names(write=False))


def test_the_language_server_tools_need_a_usable_server(box: Toolbox) -> None:
    with LspHub(configs={}) as hub:
        box.lsp = hub
        assert not set(LSP_TOOLS) & set(box.tool_names(write=False))
        with mock.patch.object(LspHub, "problem", return_value=""):
            names = box.tool_names(write=False)
        assert set(LSP_TOOLS) <= set(names)


# -- locate
def test_a_definition_is_found_by_name_path_or_qualified_name(box: Toolbox) -> None:
    rel, record = box.locate("pkg/base.py:Mid.run")
    assert (rel, record["q"], record["l"]) == ("pkg/base.py", "Mid.run", 12)
    assert box.locate("Leaf.own")[0] == "pkg/leaf.py"
    assert box.locate("Leaf/own")[1]["q"] == "Leaf.own"
    assert box.locate("own")[1]["q"] == "Leaf.own"
    assert box.locate("Mid")[1]["k"] == "class"


def test_a_variable_is_found_too(box: Toolbox) -> None:
    rel, record = box.locate("TOP")
    assert rel == "pkg/leaf.py"
    assert record["l"] == 24


def test_a_line_names_the_innermost_definition_around_it(box: Toolbox) -> None:
    rel, record = box.locate("pkg/base.py:13")
    assert (rel, record["q"]) == ("pkg/base.py", "Mid.run")
    assert box.locate("pkg/base.py:11")[1]["q"] == "Mid"


def test_a_line_outside_every_definition_is_refused(box: Toolbox) -> None:
    with pytest.raises(ToolError, match=r"Line 3 of pkg/leaf.py is in no definition"):
        box.locate("pkg/leaf.py:3")


def test_a_file_hint_may_be_the_end_of_the_path(box: Toolbox) -> None:
    assert box.locate("base.py:Mid.run")[0] == "pkg/base.py"
    assert box.locate("pkg/base.py:Mid.run")[0] == "pkg/base.py"
    rel, record = box.locate("base.py:13")
    assert (rel, record["q"]) == ("pkg/base.py", "Mid.run")


def test_a_file_hint_that_fits_no_file_says_so(box: Toolbox) -> None:
    with pytest.raises(ToolError, match=r"There is no Python file gone.py"):
        box.locate("gone.py:Base")
    # a name that only ends alike is not a path end
    with pytest.raises(ToolError, match=r"There is no Python file til.py"):
        box.locate("til.py:helper")


def test_a_file_hint_that_fits_several_files_lists_them(box: Toolbox) -> None:
    (box.root / "other").mkdir()
    (box.root / "other" / "util.py").write_text("def helper():\n    pass\n")
    with pytest.raises(ToolError, match=r"names 2 files: other/util.py, pkg/util.py"):
        box.locate("util.py:helper")
    assert box.locate("pkg/util.py:helper#1")[0] == "pkg/util.py"


def test_an_unknown_name_is_refused_with_a_hint(box: Toolbox) -> None:
    with pytest.raises(ToolError, match=r"No definition named nothing.*find_symbol"):
        box.locate("nothing")


def test_a_guessed_name_is_answered_with_the_similar_definitions(box: Toolbox) -> None:
    with pytest.raises(ToolError) as caught:
        box.locate("Leaf.ownn")
    assert str(caught.value) == (
        "No definition named Leaf.ownn. Did you mean pkg/leaf.py:Leaf.own?"
    )


def test_a_guessed_name_in_a_named_file_looks_only_in_that_file(box: Toolbox) -> None:
    with pytest.raises(ToolError, match=r"Did you mean pkg/base.py:Base.stop\?"):
        box.locate("pkg/base.py:Base.stopp")
    with pytest.raises(ToolError, match=r"Use find_symbol"):
        box.locate("pkg/leaf.py:Base.stopp")


def test_a_non_python_file_is_refused(box: Toolbox) -> None:
    with pytest.raises(ToolError, match=r"understands only Python files.*notes.txt"):
        box.locate("docs/notes.txt:5")


def test_an_ambiguous_name_lists_candidates_with_paths(box: Toolbox) -> None:
    with pytest.raises(ToolError, match=r"run is ambiguous .*Give path:name") as raised:
        box.locate("run")
    text = str(raised.value)
    assert "pkg/base.py:Base.run" in text
    assert "pkg/base.py:Mid.run" in text
    assert "pkg/base.py:Other.run" in text


def test_a_name_defined_twice_in_a_file_is_told_apart_by_its_ordinal(
    box: Toolbox,
) -> None:
    with pytest.raises(ToolError, match=r"pkg/util.py:helper#1; pkg/util.py:helper#2"):
        box.locate("pkg/util.py:helper")
    first = box.locate("pkg/util.py:helper#1")[1]
    second = box.locate("pkg/util.py:helper#2")[1]
    assert (first["l"], second["l"]) == (1, 5)


def test_a_test_file_gives_way_to_the_project_code(box: Toolbox) -> None:
    rel, _record = box.locate("tests/test_util.py:helper")
    assert rel == "tests/test_util.py"
    with pytest.raises(ToolError, match="ambiguous"):
        box.locate(
            "helper"
        )  # two in pkg/util.py, one in the test: the code still clashes
    (box.root / "pkg" / "util.py").write_text(
        "def helper():\n    return 1\n", encoding="utf-8"
    )
    box.index.refresh("pkg/util.py")
    assert box.locate("helper")[0] == "pkg/util.py"


def test_a_path_outside_the_project_is_refused(box: Toolbox) -> None:
    with pytest.raises(ToolError, match="outside the project"):
        box.locate("../x.py:3")


# -- owners and tables
def test_the_owner_of_a_line(box: Toolbox) -> None:
    assert box.owner_of("pkg/base.py", 13) == "Mid.run"
    assert box.owner_of("pkg/base.py", 11) == "Mid"
    assert box.owner_of("pkg/leaf.py", 3) == MODULE_LEVEL == "(module level)"
    assert box.owner_of("missing.py", 1) == MODULE_LEVEL


def test_the_class_map_lists_classes_and_direct_subclasses(box: Toolbox) -> None:
    classes, subs = box.class_map()
    assert classes["Mid"] == [("pkg/base.py", "Mid")]
    assert subs["Base"] == [("pkg/base.py", "Mid")]
    assert subs["Mid"] == [("pkg/leaf.py", "Leaf")]
    assert "Leaf" not in subs


def test_the_tables_are_rebuilt_only_when_the_index_changed(box: Toolbox) -> None:
    first_classes = box.class_map()
    first_names = box.names_map()
    assert box.class_map()[0] is first_classes[0]
    assert box.names_map() is first_names
    (box.root / "pkg" / "extra.py").write_text(
        "class Extra(Mid):\n    pass\n", encoding="utf-8"
    )
    box.index.refresh("pkg/extra.py")
    classes, subs = box.class_map()
    assert "Extra" in classes
    assert ("pkg/extra.py", "Extra") in subs["Mid"]
    assert box.names_map() is not first_names
    assert "Extra" in box.names_map()


def test_the_names_map_groups_definitions_by_name(box: Toolbox) -> None:
    runs = box.names_map()["run"]
    assert sorted(rel for rel, _sym in runs) == ["pkg/base.py"] * 3
    assert "helper" in box.names_map()


# -- inheritance
def test_base_classes_and_ancestors_follow_the_project_classes(box: Toolbox) -> None:
    assert box._base_classes("pkg/leaf.py", "Leaf") == [("pkg/base.py", "Mid")]
    assert box._base_classes("pkg/base.py", "Base") == []
    assert box._base_classes("missing.py", "X") == []
    assert box._ancestors("pkg/leaf.py", "Leaf") == [
        ("pkg/base.py", "Mid"),
        ("pkg/base.py", "Base"),
    ]
    assert box._ancestors("pkg/base.py", "Base") == []


def test_a_cycle_of_bases_ends(box: Toolbox) -> None:
    (box.root / "pkg" / "loop.py").write_text(
        "class A(B):\n    pass\n\n\nclass B(A):\n    pass\n", encoding="utf-8"
    )
    box.index.refresh("pkg/loop.py")
    assert box._ancestors("pkg/loop.py", "A") == [("pkg/loop.py", "B")]


def test_a_member_is_found_in_the_nearest_base(box: Toolbox) -> None:
    found = box._inherited("Leaf.run")
    assert found is not None
    rel, record, note = found
    assert (rel, record["q"]) == ("pkg/base.py", "Mid.run")
    assert (
        note
        == "# Leaf.run is not defined in Leaf (pkg/leaf.py), inherited from Mid (pkg/base.py:12)\n"
    )
    far = box._inherited("pkg/leaf.py:Leaf.stop")
    assert far is not None
    assert far[1]["q"] == "Base.stop"


def test_a_member_that_is_not_inherited_is_none(box: Toolbox) -> None:
    assert box._inherited("Leaf.nothing") is None
    assert box._inherited("Mid") is None  # no owner part
    assert box._inherited("Unknown.run") is None
    assert box._inherited("Mid.") is None


def test_a_dataclass_init_is_explained(box: Toolbox) -> None:
    with pytest.raises(
        ToolError, match=r"Plain.__init__ is not in the source: @dataclass generates it"
    ) as plain:
        box._inherited("Plain.__init__")
    assert "__post_init__" not in str(plain.value)
    with pytest.raises(
        ToolError, match=r"Own steps afterwards: Data.__post_init__ \(pkg/leaf.py:15\)"
    ):
        box._inherited("Data.__init__")
    assert box._inherited("Mid.__init__") is None  # no dataclass


# -- bookkeeping
def test_reads_are_counted_per_file(box: Toolbox) -> None:
    box.count_read("pkg/base.py", "abc")
    box.count_read("pkg/base.py", "defgh")
    assert box.reads == {"pkg/base.py": [3, 5]}


def test_undo_groups_made_since_a_mark_become_one(box: Toolbox) -> None:
    box._push_history([("a.py", "1", "2")])
    mark = box._history_mark()
    box._push_history([("b.py", None, "x")])
    box._push_history([("c.py", "y", None)])
    box._merge_history(mark)
    assert box.history == [
        [("a.py", "1", "2")],
        [("b.py", None, "x"), ("c.py", "y", None)],
    ]
    box._merge_history(box._history_mark())  # nothing since the mark: nothing changes
    assert len(box.history) == 2


def test_the_undo_history_keeps_the_newest_groups(box: Toolbox) -> None:
    for number in range(MAX_HISTORY + 5):
        box._push_history([(f"f{number}.py", None, "x")])
    assert len(box.history) == MAX_HISTORY
    assert box.history[-1] == [(f"f{MAX_HISTORY + 4}.py", None, "x")]
    assert box.history[0][0][0] == "f5.py"


def test_a_mark_survives_the_cut_of_a_full_history(box: Toolbox) -> None:
    for number in range(MAX_HISTORY + 5):
        box._push_history([(f"f{number}.py", None, "x")])
    mark = box._history_mark()
    for name in ("a.py", "b.py", "c.py"):
        box._push_history([(name, None, "x")])
    box._merge_history(mark)
    assert [entry[0] for entry in box.history[-1]] == ["a.py", "b.py", "c.py"]
    assert box.history[-2] == [(f"f{MAX_HISTORY + 4}.py", None, "x")]
    mark = box._history_mark()
    box._push_history([("d.py", None, "x")])
    box._drop_history(mark)
    assert [entry[0] for entry in box.history[-1]] == ["a.py", "b.py", "c.py"]


def test_only_python_files_pass_the_python_check(box: Toolbox) -> None:
    assert box._python_file("pkg/base.py", "outline") == "pkg/base.py"
    assert box._python_file("./pkg/../pkg/stub.pyi", "outline") == "pkg/stub.pyi"
    with pytest.raises(
        ToolError, match=r"outline understands only Python files.*docs/notes.txt"
    ):
        box._python_file("docs/notes.txt", "outline")
    with pytest.raises(ToolError, match="outside the project"):
        box._python_file("../x.py", "outline")
