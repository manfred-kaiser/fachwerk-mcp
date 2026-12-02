# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Where new code goes: the import block of a file and the comments above a definition."""

from __future__ import annotations

import ast

import pytest

from fachwerk_mcp.code.insert import comment_block_start, import_block_position

WITH_IMPORTS = '''"""Module text."""

from __future__ import annotations

import os
import sys

LIMIT = 3
'''


def position(text: str) -> tuple[int, bool, bool]:
    return import_block_position(ast.parse(text), text.splitlines())


def test_below_the_last_import_of_the_top_block() -> None:
    assert position(WITH_IMPORTS) == (6, True, True)


def test_below_the_docstring_when_there_are_no_imports() -> None:
    assert position('"""Doc."""\n\nLIMIT = 3\n') == (1, False, True)


def test_at_the_top_without_docstring_and_imports() -> None:
    assert position("LIMIT = 3\n") == (0, False, False)


def test_an_empty_file_has_the_top_as_position() -> None:
    assert position("") == (0, False, False)


def test_imports_without_a_docstring() -> None:
    assert position("import os\n\nX = 1\n") == (1, True, False)


def test_a_multi_line_import_counts_up_to_its_last_line() -> None:
    assert position("from os import (\n    path,\n    sep,\n)\n\nX = 1\n")[0] == 4


def test_only_the_first_block_counts() -> None:
    text = "import os\n\nX = 1\n\nimport sys\n"
    assert position(text) == (1, True, False)


def test_a_string_that_is_not_first_is_no_docstring() -> None:
    assert position("X = 1\n'''later'''\n") == (0, False, False)


def test_the_position_never_exceeds_the_lines_given() -> None:
    tree = ast.parse("import os\nimport sys\n")
    assert import_block_position(tree, ["import os"])[0] == 1


def test_crlf_text_gives_the_same_position() -> None:
    text = WITH_IMPORTS.replace("\n", "\r\n")
    assert position(text) == (6, True, True)


def test_unicode_source_is_no_problem() -> None:
    assert position('"""Grüße ☃."""\n\nimport os\n\nNAME = "ä"\n') == (3, True, True)


def test_a_syntax_error_is_the_callers_business() -> None:
    with pytest.raises(SyntaxError):
        position("def broken(:\n")


def test_a_comment_block_above_a_definition_belongs_to_it() -> None:
    lines = ["x = 1", "", "# one", "# two", "def f(): ..."]
    assert comment_block_start(lines, 4, 0) == 2


def test_no_comment_leaves_the_index() -> None:
    assert comment_block_start(["x = 1", "def f(): ..."], 1, 0) == 1


def test_a_comment_with_another_indentation_does_not_belong() -> None:
    lines = ["class A:", "    # inside", "    def f(self): ..."]
    assert comment_block_start(lines, 2, 4) == 1
    assert comment_block_start(lines, 2, 0) == 2
    assert comment_block_start(["    # deep", "def f(): ..."], 1, 0) == 1


def test_a_blank_line_ends_the_comment_block() -> None:
    assert comment_block_start(["# far", "", "# near", "def f(): ..."], 3, 0) == 2


def test_the_block_may_reach_the_start_of_the_file() -> None:
    assert comment_block_start(["# a", "# b", "def f(): ..."], 2, 0) == 0


def test_an_index_at_the_start_stays() -> None:
    assert comment_block_start(["def f(): ..."], 0, 0) == 0
