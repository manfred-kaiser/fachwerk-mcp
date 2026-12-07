# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The writing tools `replace_symbol`, `add_code`, `replace_in_symbol` and `check`, and the write step they share (`write`, `_commit`).

The toolbox is composed from the mixins under test and doubles (`tests/toolbox/support_writing.py`); the gate is the real one with black, isort and the built-in lint.
"""

# pylint: disable=protected-access  # `_commit` and `_plan_*` are the steps under test

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import ToolError
from fachwerk_mcp.code.toolbox.plans import Plan
from tests.toolbox.support_writing import (
    HEADLINE,
    SHOUT,
    build_project,
    make_box,
    snapshot,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.toolbox.support_writing import Box

DUP = (
    "class A:\n    @property\n    def v(self) -> int:\n        return 1\n\n"
    "    @v.setter\n    def v(self, value: int) -> None:\n        pass\n"
)
TWINS = (
    "class First:\n    def run(self) -> int:\n        return 1\n\n\n"
    "class Second:\n    def run(self) -> int:\n        return 2\n"
)
TABS = "class T:\n\tdef a(self) -> int:\n\t\treturn 1\n"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return build_project(
        tmp_path / "shop", {"dup.py": DUP, "tabs.py": TABS, "twins.py": TWINS}
    )


@pytest.fixture
def box(root: Path) -> Box:
    return make_box(root)


def text(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def refused(box: Box, call: Callable[[], object]) -> str:
    """Return the text of the `ToolError` a call raises (the files stay as they are: the caller checks that)."""
    assert box.version == 0
    with pytest.raises(ToolError) as caught:
        call()
    return str(caught.value)


# -- replace_symbol
def test_replace_symbol_changes_only_the_definition_and_reports(
    root: Path, box: Box
) -> None:
    before = text(root, "pkg/models.py")
    answer = box.replace_symbol("pkg/models.py", "Article.headline", HEADLINE)
    after = text(root, "pkg/models.py")
    assert answer.startswith("pkg/models.py written.")
    assert "Checks: syntax ok" in answer
    assert "def headline(self, width: int = 30) -> str:" in after
    assert "def publish" in after
    assert after.replace(HEADLINE, "") != before  # something was replaced
    assert before.count("class ") == after.count("class ")
    assert "FOLLOW Article.headline" in answer
    assert box.followed == [[("pkg/models.py", "Article.headline")]]


def test_a_write_is_bookkept(root: Path, box: Box) -> None:
    box.replace_symbol("pkg/models.py", "Article.headline", HEADLINE)
    assert box.version == 1
    assert [c.rel for c in box.changes] == ["pkg/models.py"]
    assert "Article.headline" in box.changes[0].summary
    assert box.changes[0].check.startswith("Checks: syntax ok")
    assert box.changes[0].before is not None
    assert [[entry[0] for entry in group] for group in box.history] == [
        ["pkg/models.py"]
    ]
    assert box.history[0][0][2] == text(root, "pkg/models.py")
    assert box.told == [(["pkg/models.py"], False)]
    signature = next(
        sym["s"]
        for sym in box.index.files["pkg/models.py"]["symbols"]
        if sym["q"] == "Article.headline"
    )
    assert "width: int=30" in signature


def test_the_gate_writes_the_text_as_submitted_without_formatting_it(
    root: Path, box: Box
) -> None:
    submitted = "def slugify_title(title:str)->str:\n  '''Return a slug.'''\n  return title.lower()"
    answer = box.replace_symbol("pkg/services.py", "slugify_title", submitted)
    assert "def slugify_title(title:str)->str:" in text(root, "pkg/services.py")
    assert "formatted" not in answer


def test_a_definition_that_is_already_like_this_is_no_change(box: Box) -> None:
    first = box.replace_symbol("pkg/models.py", "Article.headline", HEADLINE)
    again = box.replace_symbol("pkg/models.py", "Article.headline", HEADLINE)
    assert first.startswith("pkg/models.py written.")
    assert again == "No change: pkg/models.py is already like this."
    assert box.version == 1
    assert len(box.history) == 1


def test_code_that_does_not_parse_changes_nothing(root: Path, box: Box) -> None:
    before = snapshot(root)
    message = refused(
        box,
        lambda: box.replace_symbol(
            "pkg/models.py",
            "Article.headline",
            "    def headline(self, width:\n        return 1\n",
        ),
    )
    assert "not valid Python" in message
    assert "Nothing was written" in message
    assert snapshot(root) == before


def test_a_placeholder_instead_of_the_whole_definition_is_refused(
    root: Path, box: Box
) -> None:
    before = snapshot(root)
    message = refused(
        box,
        lambda: box.replace_symbol(
            "pkg/models.py",
            "Article.headline",
            "    def headline(self, width: int = 30) -> str:\n        # ... rest unchanged\n        return self.title\n",
        ),
    )
    assert "placeholder comment" in message
    assert snapshot(root) == before


def test_a_pasted_block_that_does_not_fit_is_refused_and_the_file_stays(
    root: Path, box: Box
) -> None:
    before = snapshot(root)
    message = refused(
        box,
        lambda: box.replace_symbol(
            "pkg/models.py",
            "Article.headline",
            HEADLINE + "\n\nclass Extra:\n    pass\n",
        ),
    )
    assert "outside of what was meant" in message
    assert "`code_add_code`" in message
    assert snapshot(root) == before
    assert box.changes == []
    assert box.version == 0


def test_a_new_helper_next_to_the_replaced_function_is_accepted(
    root: Path, box: Box
) -> None:
    """New definitions in `new_source` that sit beside the replaced one (same parent, not in the file yet) are part of what the call means."""
    submitted = (
        "def _words(title: str) -> list[str]:\n    return title.split()\n\n\n"
        "def slugify_title(title: str) -> str:\n"
        "    return '-'.join(_words(title)).lower()\n"
    )
    answer = box.replace_symbol("pkg/services.py", "slugify_title", submitted)
    after = text(root, "pkg/services.py")
    assert answer.startswith("pkg/services.py written.")
    assert "def _words(title: str) -> list[str]:" in after
    assert "return '-'.join(_words(title)).lower()" in after


def test_a_new_method_next_to_the_replaced_method_is_accepted(
    root: Path, box: Box
) -> None:
    submitted = (
        HEADLINE + "\n    def subtitle(self) -> str:\n        return self.title\n"
    )
    answer = box.replace_symbol("pkg/models.py", "Article.headline", submitted)
    after = text(root, "pkg/models.py")
    assert answer.startswith("pkg/models.py written.")
    assert "    def subtitle(self) -> str:" in after
    assert "def publish" in after


def test_a_definition_that_the_file_already_has_cannot_ride_along_in_new_source(
    root: Path, box: Box
) -> None:
    """`publish` is already a method of `Article`: pasting it next to the replaced one would define it twice."""
    before = snapshot(root)
    message = refused(
        box,
        lambda: box.replace_symbol(
            "pkg/models.py",
            "Article.headline",
            HEADLINE + "\n    def publish(self) -> None:\n        pass\n",
        ),
    )
    assert "outside of what was meant" in message
    assert snapshot(root) == before


def test_a_new_definition_in_another_place_than_the_replaced_one_is_still_refused(
    root: Path, box: Box
) -> None:
    """The new class is not beside the method (another parent): it belongs in its own change."""
    before = snapshot(root)
    message = refused(
        box,
        lambda: box.replace_symbol(
            "pkg/models.py",
            "Article.headline",
            HEADLINE + "\n\nclass Extra:\n    pass\n",
        ),
    )
    assert "added Extra" in message
    assert snapshot(root) == before


def test_a_wrong_name_is_refused_and_points_to_rename_symbol(
    root: Path, box: Box
) -> None:
    before = snapshot(root)
    answer = box.replace_symbol(
        "pkg/models.py", "Article.headline", HEADLINE.replace("headline", "cut")
    )
    assert "Article.headline is to be replaced" in answer
    assert "rename_symbol" in answer
    assert snapshot(root) == before


def test_a_missing_symbol_points_to_outline(box: Box) -> None:
    answer = box.replace_symbol("pkg/models.py", "Article.nope", HEADLINE)
    assert answer == (
        "Article.nope not found in pkg/models.py. code_read pkg/models.py shows the names. Nothing was written."
    )


def test_other_files_than_python_are_refused(box: Box) -> None:
    message = refused(box, lambda: box.replace_symbol("notes.txt", "x", HEADLINE))
    assert "understands only Python files" in message
    assert "tools of your client" in message


def test_a_name_defined_twice_is_told_apart_by_an_ordinal(root: Path, box: Box) -> None:
    box.replace_symbol(
        "dup.py",
        "A.v#2",
        "    @v.setter\n    def v(self, value: int) -> None:\n        print(value)\n",
    )
    written = text(root, "dup.py")
    assert "return 1" in written
    assert "print(value)" in written


def test_a_module_variable_is_replaced_as_a_whole(root: Path) -> None:
    build_project(root, {"consts.py": "LIMIT = 10\nNAME: str = 'a'\n"})
    box = make_box(root)
    box.replace_symbol("consts.py", "LIMIT", "LIMIT = 25")
    assert text(root, "consts.py") == "LIMIT = 25\nNAME: str = 'a'\n"
    answer = box.replace_symbol("consts.py", "NAME", "OTHER = 1")
    assert "binds OTHER, but the variable NAME is to be replaced" in answer
    assert "NAME" in text(root, "consts.py")


def test_a_place_indented_with_tabs_is_refused_with_the_next_step(
    root: Path, box: Box
) -> None:
    before = snapshot(root)
    answer = box.replace_symbol(
        "tabs.py", "T.a", "    def a(self) -> int:\n        return 2\n"
    )
    assert "indented with tabs" in answer
    assert "replace_in_symbol or edit_file" in answer
    assert snapshot(root) == before


def test_crlf_line_ends_survive_a_replace(root: Path) -> None:
    (root / "crlf.py").write_bytes(
        b"def one() -> int:\r\n    return 1\r\n\r\n\r\ndef two() -> int:\r\n    return 2\r\n"
    )
    box = make_box(root)
    box.replace_symbol("crlf.py", "one", "def one() -> int:\n    return 11\n")
    data = (root / "crlf.py").read_bytes()
    assert b"return 11\r\n" in data
    assert b"\r\n" in data
    assert data.count(b"\n") == data.count(b"\r\n")


# -- add_code
def test_add_code_in_every_place(root: Path, box: Box) -> None:
    box.add_code("pkg/models.py", SHOUT, "Article", "end")
    box.add_code("pkg/models.py", "    kind = 'article'", "Article", "start")
    box.add_code(
        "pkg/models.py", "def helper() -> int:\n    return 1", "Comment", "after"
    )
    box.add_code(
        "pkg/models.py", "def first() -> int:\n    return 0", "Article", "before"
    )
    written = text(root, "pkg/models.py")
    assert written.index("def first") < written.index("class Article")
    assert written.index('"""An article of the shop."""') < written.index("kind =")
    assert written.index("kind =") < written.index("def __init__")
    assert written.index("def headline") < written.index("def shout")
    assert written.index("def shout") < written.index("class Comment")
    assert written.rstrip().endswith("return 1")
    assert "\n\n\ndef first() -> int:\n    return 0\n\n\nclass Article" in written
    assert "def shout(self) -> str:" in written


START_CLASSES = {
    "fields.py": (
        'class Row:\n    """Doc."""\n\n    task: str\n    arm: str = "own"\n\n'
        "    def total(self) -> int:\n        return 1\n"
    ),
    "methods.py": (
        'class Row:\n    """Doc."""\n\n    def total(self) -> int:\n        return 1\n'
    ),
    "only_doc.py": 'class Row:\n    """Doc."""\n',
}


@pytest.mark.parametrize(
    ("rel", "expected"),
    [
        (
            "fields.py",
            'class Row:\n    """Doc."""\n\n    extra: int = 0\n    task: str\n',
        ),
        (
            "methods.py",
            'class Row:\n    """Doc."""\n\n    extra: int = 0\n\n    def total(self)',
        ),
        ("only_doc.py", 'class Row:\n    """Doc."""\n\n    extra: int = 0\n'),
    ],
    ids=["next to the fields", "in front of a method", "after the docstring only"],
)
def test_add_code_at_the_start_of_a_class_goes_behind_the_docstring_next_to_the_fields(
    tmp_path: Path, rel: str, expected: str
) -> None:
    project = build_project(tmp_path / "shop", START_CLASSES)
    box = make_box(project)
    box.add_code(rel, "    extra: int = 0", "Row", "start")
    assert text(project, rel).startswith(expected)


def test_add_code_without_a_symbol_goes_below_the_imports_or_to_the_end(
    root: Path, box: Box
) -> None:
    box.add_code("pkg/services.py", "import json", "", "start")
    box.add_code(
        "pkg/services.py", "def last() -> int:\n    return json.loads('1')", "", "end"
    )
    written = text(root, "pkg/services.py")
    assert written.index("from pkg.models import") < written.index("import json")
    assert written.index("import json") < written.index("def published_titles")
    assert written.rstrip().endswith("return json.loads('1')")
    assert "\n\n\ndef last()" in written


def test_add_code_creates_a_new_file_and_tells_the_servers(
    root: Path, box: Box
) -> None:
    answer = box.add_code("pkg/extra.py", "VALUE = 1\n")
    assert answer.startswith("pkg/extra.py written.")
    assert text(root, "pkg/extra.py") == "VALUE = 1\n"
    assert box.changes[0].before is None
    assert box.history[0][0][1] is None
    assert box.told == [(["pkg/extra.py"], True)]
    assert "pkg/extra.py" in box.index.files


def test_add_code_before_a_definition_keeps_the_blank_lines(
    root: Path, box: Box
) -> None:
    box.add_code(
        "pkg/services.py",
        "def first() -> int:\n    return 0",
        "published_titles",
        "before",
    )
    assert "\n\n\ndef first() -> int:\n    return 0\n\n\ndef published_titles" in text(
        root, "pkg/services.py"
    )


def test_add_code_refuses_a_name_that_exists(root: Path, box: Box) -> None:
    before = snapshot(root)
    answer = box.add_code(
        "pkg/models.py",
        "    def publish(self) -> None:\n        pass\n",
        "Article",
        "end",
    )
    assert answer == (
        "Article.publish already exists in pkg/models.py. Nothing was written. To change it use replace_symbol, otherwise choose another name."
    )
    assert snapshot(root) == before


def test_add_code_refuses_a_bad_place_and_a_variable_without_a_body(
    root: Path, box: Box
) -> None:
    build_project(root, {"consts.py": "LIMIT = 10\n"})
    box = make_box(root)
    assert box.add_code("pkg/models.py", "x = 1", "Article", "middle") == (
        "where must be 'before', 'after', 'start' or 'end'. Nothing was written."
    )
    assert "Article.nope not found in pkg/models.py" in box.add_code(
        "pkg/models.py", "x = 1", "Article.nope", "after"
    )
    answer = box.add_code("consts.py", "x = 1", "LIMIT", "end")
    assert "LIMIT is a variable without a body" in answer
    assert text(root, "consts.py") == "LIMIT = 10\n"


def test_add_code_next_to_a_variable_leaves_no_blank_lines(root: Path) -> None:
    build_project(root, {"consts.py": "LIMIT = 10\n"})
    box = make_box(root)
    box.add_code("consts.py", "NAME = 'a'", "LIMIT", "after")
    assert text(root, "consts.py") == "LIMIT = 10\nNAME = 'a'\n"


def test_add_code_in_a_class_indented_with_tabs_is_refused(
    root: Path, box: Box
) -> None:
    answer = box.add_code(
        "tabs.py", "    def b(self) -> int:\n        return 2\n", "T", "end"
    )
    assert "indented with tabs" in answer
    assert text(root, "tabs.py") == TABS


# -- replace_in_symbol
def test_replace_in_symbol_changes_one_place(root: Path, box: Box) -> None:
    answer = box.replace_in_symbol(
        "pkg/models.py",
        "Article.publish",
        "self.published = True",
        "self.published = bool(1)",
    )
    assert answer.startswith("pkg/models.py written.")
    assert "bool(1)" in text(root, "pkg/models.py")
    assert text(root, "pkg/models.py").count("self.published") == 2


def test_whole_lines_replaced_without_a_final_line_break_stay_lines(
    root: Path, box: Box
) -> None:
    answer = box.replace_in_symbol(
        "pkg/models.py",
        "Article.publish",
        "self.published = True\n",
        "self.published = bool(1)",
    )
    assert answer.startswith("pkg/models.py written."), answer
    assert "        self.published = bool(1)\n" in text(root, "pkg/models.py")


def test_a_text_that_is_not_there_names_the_similar_lines(root: Path, box: Box) -> None:
    before = snapshot(root)
    answer = box.replace_in_symbol(
        "pkg/models.py", "Article.headline", "retrun self.title", "return 1"
    )
    assert "old_string does not occur in Article.headline" in answer
    assert "Similar lines" in answer
    assert "return self.title" in answer
    assert snapshot(root) == before


def test_a_text_that_occurs_several_times_asks_for_more_context(box: Box) -> None:
    answer = box.replace_in_symbol(
        "pkg/models.py", "Article.headline", "self.title", "title"
    )
    assert "occurs 3 times in Article.headline" in answer
    assert "allow_multiple=true to replace all 3" in answer


def test_regex_mode_replaces_every_match_and_names_the_lines(
    root: Path, box: Box
) -> None:
    answer = box.replace_in_symbol(
        "pkg/models.py",
        "Article.headline",
        r"self\.title",
        "self.name",
        mode="regex",
        allow_multiple=True,
    )
    assert "3 places replaced" in answer
    assert text(root, "pkg/models.py").count("self.name") == 3


def test_an_unknown_mode_is_refused(box: Box) -> None:
    answer = box.replace_in_symbol(
        "pkg/models.py", "Article.headline", "x", "y", mode="fuzzy"
    )
    assert (
        answer == 'mode must be "literal" or "regex", not "fuzzy". Nothing was written.'
    )


def test_a_text_that_differs_only_in_layout_is_replaced_and_the_note_says_so(
    root: Path,
) -> None:
    build_project(
        root,
        {
            "layout.py": "def call() -> list[int]:\n    return sorted(\n        [3, 1, 2],\n        reverse=True,\n    )\n"
        },
    )
    box = make_box(root)
    answer = box.replace_in_symbol(
        "layout.py", "call", "sorted([3, 1, 2], reverse=True)", "sorted([3, 1, 2])"
    )
    assert "matched only after the layout was aligned" in answer
    assert "sorted([3, 1, 2])" in text(root, "layout.py")


def test_an_edit_outside_the_named_definition_cannot_sneak_in(
    root: Path, box: Box
) -> None:
    before = snapshot(root)
    message = refused(
        box,
        lambda: box.replace_in_symbol(
            "pkg/models.py",
            "Article.headline",
            'return self.title[: width - 1] + "…"',
            'return self.title[: width - 1] + "…"\n\n\nclass Sneaky:\n    pass',
        ),
    )
    assert "outside of what was meant" in message
    assert snapshot(root) == before


def test_replace_in_symbol_works_on_a_variable(root: Path) -> None:
    build_project(root, {"consts.py": "LIMIT = 10\nOTHER = 10\n"})
    box = make_box(root)
    box.replace_in_symbol("consts.py", "LIMIT", "10", "20")
    assert text(root, "consts.py") == "LIMIT = 20\nOTHER = 10\n"


# -- the plan helpers and the write step
def test_run_plan_gives_a_refusal_back_and_adds_the_note(root: Path, box: Box) -> None:
    before = text(root, "pkg/models.py")
    assert box._run_plan("pkg/models.py", before, "refused") == "refused"
    answer = box._run_plan(
        "pkg/models.py",
        before,
        Plan(before.replace("= 40", "= 41"), note="Note: it was changed."),
    )
    assert answer.endswith(" Note: it was changed.")
    assert "= 41" in text(root, "pkg/models.py")


def test_write_refuses_with_a_tool_error_and_writes_nothing(
    root: Path, box: Box
) -> None:
    before = snapshot(root)
    with pytest.raises(ToolError, match="would not be valid Python"):
        box.write("pkg/models.py", text(root, "pkg/models.py"), "def broken(:\n")
    assert snapshot(root) == before
    assert box.history == []


def test_commit_without_follow_up_leaves_the_facts_to_the_caller(
    root: Path, box: Box
) -> None:
    before = text(root, "pkg/services.py")
    verdict = box.gate.check("pkg/services.py", before, before + "\n\nVALUE = 1\n")
    answer = box._commit("pkg/services.py", before, verdict, None, follow=False)
    assert answer.startswith("pkg/services.py written.")
    assert "FOLLOW" not in answer
    assert box.followed == []


# -- check
def test_check_reports_without_changing_anything(root: Path, box: Box) -> None:
    before = snapshot(root)
    answer = box.check("pkg/services.py")
    assert answer.startswith("pkg/services.py: Checks:")
    assert "universal lint: 0 new findings" in answer
    assert snapshot(root) == before
    assert (box.version, box.changes, box.history) == (0, [], [])


def test_check_caps_the_findings_and_gives_the_rest_on_request(root: Path) -> None:
    many = "".join(f"import mod{i}\n" for i in range(15))
    build_project(root, {"many.py": many + "\n\ndef f() -> int:\n    return 1\n"})
    box = make_box(root)
    answer = box.check("many.py")
    assert "15 advice" in answer
    assert answer.count("F401 [") == 10
    assert (
        "(+5 more findings, by rule: F401 (5x); `code_check` with all_findings=true shows all)"
        in answer
    )
    everything = box.check("many.py", all_findings=True)
    assert everything.count("F401 [") == 15
    assert "more findings" not in everything


def test_check_names_the_interpreter(root: Path, box: Box) -> None:
    build_project(root, {"loose.py": "def f( x:int )->int:\n    return x\n"})
    assert "Interpreter:" in box.check("loose.py")


def test_check_refuses_a_path_outside_the_project(box: Box) -> None:
    with pytest.raises(ToolError):
        box.check("../outside.py")


# -- line numbers follow the syntax tree, not `str.splitlines`
LINE_BREAKERS = {
    "form feed": "def one() -> int:\n    return 1\n\n\x0c\ndef two() -> int:\n    return 2\n\n\ndef three() -> int:\n    return 3\n",
    "line separator": "S = 'a\u2028b'\n\n\ndef two() -> int:\n    return 2\n\n\ndef three() -> int:\n    return 3\n",
}


@pytest.mark.parametrize("kind", sorted(LINE_BREAKERS))
def test_a_character_that_splitlines_breaks_at_does_not_shift_the_edit(
    root: Path, kind: str
) -> None:
    build_project(root, {"odd.py": LINE_BREAKERS[kind]})
    box = make_box(root)
    box.replace_symbol("odd.py", "three", "def three() -> int:\n    return 33\n")
    assert text(root, "odd.py").endswith("def three() -> int:\n    return 33\n")
    assert text(root, "odd.py").count("return 3") == 1
    box.add_code("odd.py", "def four() -> int:\n    return 4\n", "three", "after")
    box.replace_in_symbol("odd.py", "two", "return 2", "return 22")
    written = text(root, "odd.py")
    assert "return 22" in written
    assert written.count("def ") == (4 if kind == "form feed" else 3)
    assert ("\x0c" in written) == (kind == "form feed")
    assert ("\u2028" in written) == (kind == "line separator")


def test_the_first_write_names_the_target_version_and_later_writes_do_not(
    box: Box,
) -> None:
    first = box.add_code("pkg/models.py", "FIRST = 1\n")
    assert "Syntax checked against Python " in first
    assert "set requires-python in pyproject.toml to pin it" in first
    second = box.add_code("pkg/models.py", "SECOND = 2\n")
    assert "Syntax checked against" not in second


# -- add_code: imports go to the import block of the file
IMPORT_FILES = {
    "plain": "import os\nimport re\n\n\ndef f() -> int:\n    return os.getpid()\n",
    "doc": '"""Doc."""\n\nimport os\n\n\ndef f() -> int:\n    return os.getpid()\n',
    "future": '"""Doc."""\n\nfrom __future__ import annotations\n\nimport os\n\n\ndef f() -> int:\n    return os.getpid()\n',
    "none": "def f() -> int:\n    return 1\n",
    "none_doc": '"""Doc."""\n\n\ndef f() -> int:\n    return 1\n',
    "header": "#!/usr/bin/env python3\n# Copyright\n\n\ndef f() -> int:\n    return 1\n",
}


@pytest.fixture
def import_root(tmp_path: Path) -> Path:
    files = {f"{name}.py": body for name, body in IMPORT_FILES.items()}
    return build_project(tmp_path / "imp", files)


@pytest.mark.parametrize(
    ("name", "above"),
    [
        ("plain", "import re\nimport sys\n\n\ndef f"),
        ("doc", '"""Doc."""\n\nimport os\nimport sys\n\n\ndef f'),
        (
            "future",
            "from __future__ import annotations\n\nimport os\nimport sys\n\n\ndef f",
        ),
        ("none", "import sys\n\ndef f"),
        ("none_doc", '"""Doc."""\n\nimport sys\n\n\ndef f'),
        ("header", "# Copyright\n\nimport sys\n\n\ndef f"),
    ],
)
@pytest.mark.parametrize("where", ["after", "end", "start"])
def test_add_code_puts_an_import_into_the_import_block(
    import_root: Path, name: str, above: str, where: str
) -> None:
    box = make_box(import_root)
    box.add_code(f"{name}.py", "import sys", "", where)
    written = text(import_root, f"{name}.py")
    assert above in written
    assert written.count("import sys") == 1
    assert written.rstrip().endswith(("return os.getpid()", "return 1"))


def test_add_code_puts_a_future_import_above_the_other_imports(
    import_root: Path,
) -> None:
    box = make_box(import_root)
    box.add_code("doc.py", "from __future__ import annotations")
    assert text(import_root, "doc.py").startswith(
        '"""Doc."""\n\nfrom __future__ import annotations\n\nimport os\n'
    )
    box.add_code("future.py", "from __future__ import division")
    assert "annotations\nfrom __future__ import division\n\nimport os" in text(
        import_root, "future.py"
    )


def test_add_code_does_not_repeat_an_import_that_is_there(import_root: Path) -> None:
    box = make_box(import_root)
    answer = box.add_code("plain.py", "import os")
    assert "already imported" in answer
    assert text(import_root, "plain.py") == IMPORT_FILES["plain"]
    box.add_code("plain.py", "from os import path, sep\nimport os")
    assert "from os import path, sep\n" in text(import_root, "plain.py")
    box.add_code("plain.py", "from os import path, getcwd")
    assert "from os import getcwd\n" in text(import_root, "plain.py")
    assert text(import_root, "plain.py").count("path") == 1


def test_add_code_with_an_import_and_code_goes_to_the_end(import_root: Path) -> None:
    box = make_box(import_root)
    box.add_code("plain.py", "import sys\nX = sys.argv")
    assert text(import_root, "plain.py").rstrip().endswith("X = sys.argv")


def test_a_bare_name_that_two_classes_share_changes_neither(
    box: Box, root: Path
) -> None:
    """Two classes with a method of the same name: the bare name must not pick one of them, the qualified name names exactly one."""
    before = text(root, "twins.py")
    new = "    def run(self) -> int:\n        return 9\n"
    answer = box.replace_symbol("twins.py", "run", new)
    assert answer.startswith("run not found in twins.py")
    assert "Nothing was written" in answer
    assert text(root, "twins.py") == before
    box.replace_symbol("twins.py", "Second.run", new)
    assert text(root, "twins.py").count("return 9") == 1
    assert "return 1" in text(root, "twins.py")


def test_allow_multiple_replaces_every_occurrence_of_a_literal_text(
    root: Path, box: Box
) -> None:
    answer = box.replace_in_symbol(
        "pkg/models.py",
        "Article.headline",
        "self.title",
        "self.name",
        allow_multiple=True,
    )
    assert "3 places replaced" in answer
    source = text(root, "pkg/models.py")
    assert source.count("self.name") == 3
    assert (
        "self.title\n" not in source.split("def headline")[1].split("class Comment")[0]
    )
    assert "self.title = title" in source, "the other definitions stay as they are"
