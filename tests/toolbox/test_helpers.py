# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The stateless helpers of the toolbox: output limits, texts for the model, name and import helpers, `changes`, atomic writes."""

from __future__ import annotations

import ast
import errno
import json
import os
import stat
from typing import TYPE_CHECKING
from unittest import mock

import pytest

from fachwerk_mcp.code.pyast import imported_module
from fachwerk_mcp.code.toolbox import constants, helpers
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    batch_paths,
    clip,
    content_hash,
    file_hash,
    file_signature,
    intended_heads,
    is_test_path,
    load_changes,
    local_use_lines,
    missing_text_hint,
    module_name,
    os_error_text,
    output_limit,
    parse_changes,
    parts_of,
    rewrite_imports,
    similar_lines,
    tolerant_matches,
    top_level_names,
    use_lines,
    write_atomically,
)

if TYPE_CHECKING:
    from pathlib import Path


# -- output limits and clipping
def test_output_limit_clamps_the_parameter() -> None:
    assert output_limit(0) == constants.MAX_OUTPUT
    assert output_limit(-5) == constants.MAX_OUTPUT
    assert output_limit(10) == 500
    assert output_limit(2000) == 2000
    assert output_limit(10**9) == constants.MAX_LIMIT
    assert output_limit(0, default=123) == 123


def test_a_short_text_is_not_clipped() -> None:
    assert clip("short", 500) == "short"


def test_a_long_text_is_cut_at_the_end_of_a_line() -> None:
    text = "\n".join(f"Line {i}: " + "word " * 8 for i in range(100))
    cut = clip(text, 500)
    body, hint = cut.split("\n[Output shortened, ")
    assert body.endswith("word")
    assert len(body) <= 500
    assert 100 - body.count("\n") - 1 == int(hint.split()[0])
    assert hint.endswith("narrow the request]")


def test_a_long_text_without_line_ends_is_cut_at_a_space() -> None:
    cut = clip("word " * 200, 100)
    body = cut.split("\n[Output shortened")[0]
    assert body.endswith("word")
    assert len(body) <= 100


# -- texts for the model
def test_similar_lines_name_the_closest_lines_with_their_numbers() -> None:
    text = "def alpha():\n    pass\n\ndef betaa(x):\n    pass\n"
    found = similar_lines(text, "def beta(x):\n    pass")
    assert found.startswith(" Similar lines: 4: def betaa(x):")
    assert found.endswith(".")
    assert similar_lines(text, "zzzzzzzz") == ""
    assert similar_lines("", "anything") == ""


def test_a_text_that_differs_only_in_layout_is_named_as_such() -> None:
    text = "x = foo(\n    alpha,\n    beta,\n)\n"
    hint = missing_text_hint(text, "x = foo(alpha, beta,)")
    assert "different spaces, indentation or line breaks" in hint
    assert missing_text_hint("zzzz\n", "b = 2") == ""
    assert "Similar lines" in missing_text_hint(
        "value = compute(1)\n", "value = compute(2)"
    )


# -- tolerant matching
def test_wrapped_lines_indentation_and_trailing_commas_do_not_matter() -> None:
    text = "x = foo(\n    alpha,\n    beta,\n)\n"
    for wanted in (
        "x = foo(alpha, beta)",
        "foo(alpha,beta,)",
        "x   =   foo( alpha , beta )",
    ):
        assert len(tolerant_matches(text, wanted)) == 1, wanted
    start, end = tolerant_matches(text, "foo(alpha, beta)")[0]
    assert text[start:end] == "foo(\n    alpha,\n    beta,\n)"


def test_words_stay_apart_and_strings_stay_exact() -> None:
    assert tolerant_matches("foo bar\n", "foobar") == []
    assert tolerant_matches("s = 'a  b'\n", "s = 'a b'") == []
    assert tolerant_matches("s = 'a b'\n", 's = "a b"') == []
    assert len(tolerant_matches("s = 'a b'\n", "s = 'a b'")) == 1
    assert tolerant_matches("anything\n", "   ") == []


def test_two_places_are_two_spans() -> None:
    assert len(tolerant_matches("a = f(1)\nb = f(1)\n", "f( 1 )")) == 2


# -- names, modules and import helpers
def test_a_name_path_is_split_at_dots_and_slashes() -> None:
    assert parts_of(" Class.method ") == ["Class", "method"]
    assert parts_of("Class/method") == ["Class", "method"]
    assert parts_of("") == []


def test_intended_heads_by_qualified_name() -> None:
    code = "def f(a: int) -> int:\n    return a\n\nclass K:\n    x = 1\n"
    heads = intended_heads(code)
    assert set(heads) == {"f", "K"}
    assert set(intended_heads(code, "Outer")) == {"Outer.f", "Outer.K"}
    assert set(intended_heads(code, "<module>")) == {"f", "K"}
    assert intended_heads("def (:\n") == {}


def test_indented_code_is_dedented_for_the_heads() -> None:
    assert set(intended_heads("    def g(self):\n        pass\n")) == {"g"}


SOURCE = (
    "def probe():\n"  # 1
    "    return 1\n"  # 2
    "\n"
    "def local():\n"  # 4
    "    probe = 2\n"  # 5
    "    return probe\n"  # 6
    "\n"
    "def user():\n"  # 8
    "    return probe()\n"  # 9
    "\n"
    "def param(probe):\n"  # 11
    "    return probe\n"  # 12
)


def test_locals_and_parameters_are_left_out_and_real_uses_stay() -> None:
    lines = local_use_lines(ast.parse(SOURCE), "probe")
    assert lines == {5, 6, 12}
    assert 9 not in lines


def test_use_lines_cover_names_attributes_and_imports() -> None:
    tree = ast.parse(
        "from pkg import probe\n"  # 1
        "import other.probe as p\n"  # 2
        "x = probe()\n"  # 3
        "y = obj.probe\n"  # 4
        "def f(probe):\n"  # 5
        "    return probe\n"  # 6
    )
    assert use_lines(tree, "probe") == [1, 2, 3, 4]


def test_top_level_names_include_conditional_definitions() -> None:
    source = (
        "import os, sys as system\n"
        "from a import b, c as d\n"
        "X = 1\n"
        "Y: int = 2\n"
        "Z += 3\n"
        "type Alias = int\n"
        "def f(): pass\n"
        "class K:\n    inner = 1\n"
        "if X:\n    maybe = 1\n"
        "try:\n    import tomllib\nexcept ImportError:\n    tomllib = None\n"
    )
    names = top_level_names(source)
    assert names is not None
    assert {
        "os",
        "system",
        "b",
        "d",
        "X",
        "Y",
        "Z",
        "Alias",
        "f",
        "K",
        "maybe",
        "tomllib",
    } <= names
    assert "inner" not in names
    assert "sys" not in names


def test_top_level_names_are_unknown_when_they_cannot_be_told() -> None:
    assert top_level_names("def (:\n") is None
    assert top_level_names("from a import *\n") is None
    assert top_level_names("def __getattr__(name): ...\n") is None


def import_from(text: str) -> ast.ImportFrom:
    """Parse one `from ... import ...` statement."""
    node = ast.parse(text).body[0]
    assert isinstance(node, ast.ImportFrom)
    return node


def test_an_imported_module_resolves_relative_imports() -> None:
    assert imported_module(import_from("from a.b import c"), "pkg/mod.py") == "a.b"
    assert (
        imported_module(import_from("from .sibling import c"), "pkg/mod.py")
        == "pkg.sibling"
    )
    assert (
        imported_module(import_from("from ..up import c"), "pkg/sub/mod.py") == "pkg.up"
    )
    assert imported_module(import_from("from . import c"), "pkg/mod.py") == "pkg"
    assert imported_module(import_from("from ..up import c"), "mod.py") == "up"


def test_module_names_follow_the_path() -> None:
    assert module_name("pkg/mod.py") == "pkg.mod"
    assert module_name("pkg/__init__.py") == "pkg"
    assert module_name("src/pkg/mod.py") == "pkg.mod"
    assert module_name("src.py") == "src"
    assert module_name("__init__.py") == ""


def test_the_imports_of_a_moved_module_are_pointed_at_its_new_place() -> None:
    source = (
        "from blog.services import a, b\n"
        "import blog.services as svc\n"
        "from blog import services\n"
        "import blog.services\n"
        "from blog.other import c\n"
    )
    assert rewrite_imports(source, "blog.services", "blog.helpers") == (
        "from blog.helpers import a, b\n"
        "import blog.helpers as svc\n"
        "from blog import helpers\n"
        "import blog.services\n"
        "from blog.other import c\n"
    )


def test_a_broken_source_is_returned_unchanged_by_rewrite_imports() -> None:
    assert rewrite_imports("def (:\n", "a.b", "a.c") == "def (:\n"


def test_test_paths_are_told_by_the_file_name_or_a_tests_folder() -> None:
    assert is_test_path("tests/helpers.py")
    assert is_test_path("pkg/test_models.py")
    assert is_test_path("pkg/models_test.py")
    assert not is_test_path("pkg/models.py")
    assert not is_test_path("attests/models.py")


def test_the_test_command_is_detected_from_the_project(tmp_path: Path) -> None:
    assert helpers.test_command(tmp_path) == ""
    (tmp_path / "manage.py").write_text("")
    assert helpers.test_command(tmp_path) == "python manage.py test"
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    assert helpers.test_command(tmp_path) == "pytest"


def test_a_broken_pyproject_is_ignored_by_the_test_command(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool\n")
    assert helpers.test_command(tmp_path) == ""
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    assert helpers.test_command(tmp_path) == "pytest"


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("pytest.ini", "[pytest]\n"),
        ("setup.cfg", "[tool:pytest]\naddopts = -q\n"),
        ("tox.ini", "[tox]\n\n[pytest]\naddopts = -q\n"),
        ("pyproject.toml", "[tool.pytest]\n"),
        ("pyproject.toml", "[tool.pytest.ini_options]\n"),
    ],
)
def test_pytest_is_detected_from_each_place_it_is_configured(
    tmp_path: Path, name: str, text: str
) -> None:
    (tmp_path / name).write_text(text)
    assert helpers.test_command(tmp_path) == "pytest"
    assert not helpers.test_command_is_guessed(tmp_path)


def test_other_sections_of_setup_cfg_and_tox_ini_do_not_name_pytest(
    tmp_path: Path,
) -> None:
    (tmp_path / "setup.cfg").write_text("[metadata]\nname = x\n")
    (tmp_path / "tox.ini").write_text("[tox]\nenvlist = py\n")
    assert helpers.test_command(tmp_path) == ""


@pytest.mark.parametrize("folder", ["tests", "test"])
def test_a_test_folder_alone_gives_a_guessed_command(
    tmp_path: Path, folder: str
) -> None:
    (tmp_path / folder).mkdir()
    assert helpers.test_command(tmp_path) == "python -m pytest"
    assert helpers.test_command_is_guessed(tmp_path)
    (tmp_path / "manage.py").write_text("")
    assert helpers.test_command(tmp_path) == "python manage.py test"
    assert not helpers.test_command_is_guessed(tmp_path)


# -- the list `changes`
def test_changes_may_be_json_text_or_a_list() -> None:
    entry = {"tool": "write_file", "path": "a.py", "content": "x = 1\n"}
    assert load_changes([entry]) == [entry]
    assert load_changes(json.dumps([entry])) == [entry]


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not json", "not valid JSON"),
        ("{}", "must be a list of 1 to"),
        ([], "must be a list of 1 to"),
        ([{}] * (constants.MAX_CHANGES + 1), "must be a list of 1 to"),
        ("x" * (constants.MAX_BATCH_CHARS + 1), "too large"),
        (5, "must be a list of 1 to"),
    ],
)
def test_a_list_of_changes_is_checked(raw: object, message: str) -> None:
    with pytest.raises(ToolError, match=message):
        load_changes(raw)


def test_valid_changes_are_returned_as_text_fields() -> None:
    parsed = parse_changes(
        [
            {"tool": "write_file", "path": "a.py", "content": "x = 1\n"},
            {
                "tool": "edit_file",
                "path": "b.py",
                "old_string": "a",
                "new_string": "b",
                "allow_multiple": True,
            },
        ]
    )
    assert parsed[0] == {"tool": "write_file", "path": "a.py", "content": "x = 1\n"}
    assert parsed[1]["allow_multiple"] == "true"


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ("text", "Change 1: an object with tool and path expected"),
        ({"tool": "nope", "path": "a"}, "tool must be one of"),
        ({"tool": "write_file", "path": "a.py"}, "missing: content"),
        (
            {"tool": "write_file", "path": "a.py", "content": "x", "extra": "1"},
            "Unknown: extra",
        ),
        (
            {"tool": "write_file", "path": "  ", "content": "x"},
            "must be a non-empty text",
        ),
        (
            {"tool": "write_file", "path": "a.py", "content": 5},
            "content must be a non-empty text",
        ),
    ],
)
def test_a_wrong_change_is_named_and_nothing_is_written(
    entry: object, message: str
) -> None:
    with pytest.raises(ToolError, match=message) as raised:
        parse_changes([entry])
    assert constants.NOTHING_WRITTEN.search(str(raised.value))


def test_the_second_wrong_entry_is_the_one_named() -> None:
    good = {"tool": "write_file", "path": "a.py", "content": "x"}
    with pytest.raises(ToolError, match="Change 2"):
        parse_changes([good, {"tool": "write_file", "path": "b.py"}])


def test_batch_paths_never_raise() -> None:
    assert batch_paths("not json") == []
    assert batch_paths([{"path": "a.py"}, "x", {"path": 5}, {"path": "b.py"}]) == [
        "a.py",
        "b.py",
    ]
    assert batch_paths(json.dumps([{"path": "c.py"}])) == ["c.py"]


# -- the tool name tables
def test_the_tool_tables_hold_no_framework_tools() -> None:
    names = {*constants.READ_ONLY_TOOLS, *constants.WRITE_TOOLS, *constants.LSP_TOOLS}
    assert not any("django" in name or name == "find_template" for name in names)
    assert not hasattr(constants, "DJANGO_TOOLS")
    assert set(constants.LINE_TOOLS) <= set(constants.WRITE_TOOLS)
    assert set(constants.LSP_TOOLS) <= set(constants.READ_ONLY_TOOLS)
    assert not set(constants.READ_ONLY_TOOLS) & set(constants.WRITE_TOOLS)


def test_the_placeholder_comment_pattern() -> None:
    for text in (
        "# ...",
        "# …",
        "    # rest of the function unchanged",
        "# existing code",
    ):
        assert constants.PLACEHOLDER_COMMENT.search(text), text
    assert not constants.PLACEHOLDER_COMMENT.search("# compute the total")


# -- files on disk
def target(root: Path) -> Path:
    """Return a file that exists in the test folder."""
    path = root / "models.py"
    path.write_text("old\n", encoding="utf-8")
    return path


def leftovers(path: Path) -> list[str]:
    """Return the temporary files next to a file."""
    return [p.name for p in path.parent.iterdir() if p.name.startswith(".fw-write-")]


def test_the_content_is_replaced_and_the_mode_stays(tmp_path: Path) -> None:
    path = target(tmp_path)
    path.chmod(0o640)
    write_atomically(path, b"new\n")
    assert path.read_text(encoding="utf-8") == "new\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert leftovers(path) == []


def test_a_new_file_follows_the_umask(tmp_path: Path) -> None:
    new = tmp_path / "new.py"
    write_atomically(new, b"x = 1\n")
    mode = stat.S_IMODE(new.stat().st_mode)
    assert mode & 0o111 == 0
    assert mode & 0o600


@pytest.mark.parametrize(
    "step", ["os.open", "os.write", "os.fsync", "pathlib.Path.replace"]
)
def test_a_failure_at_every_step_leaves_the_old_file_and_no_temporary_file(
    tmp_path: Path,
    step: str,
) -> None:
    path = target(tmp_path)
    with (
        mock.patch(step, side_effect=OSError(errno.ENOSPC, "No space left on device")),
        pytest.raises(OSError, match="No space"),
    ):
        write_atomically(path, b"half")
    assert path.read_text(encoding="utf-8") == "old\n"
    assert leftovers(path) == []


def test_a_failure_of_the_folder_flush_after_the_rename_is_not_an_error(
    tmp_path: Path,
) -> None:
    path = target(tmp_path)
    real = os.fsync
    calls: list[int] = []

    def fsync(fd: int) -> None:
        calls.append(fd)
        if len(calls) == 2:  # the second flush is the one of the folder
            raise OSError(errno.EIO, "I/O error")
        real(fd)

    with mock.patch("os.fsync", fsync):
        write_atomically(path, b"new\n")
    assert path.read_text(encoding="utf-8") == "new\n"


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (errno.ENOSPC, "disk is full"),
        (errno.EDQUOT, "disk is full"),
        (errno.EACCES, "No permission to write"),
        (errno.EPERM, "No permission to write"),
        (errno.EROFS, "read-only"),
        (errno.ENAMETOOLONG, "too long"),
        (errno.EIO, "Input/output error; the file is unchanged"),
    ],
)
def test_a_write_error_names_the_cause_and_the_next_step(
    code: int, expected: str
) -> None:
    text = os_error_text("blog/models.py", OSError(code, os.strerror(code)))
    assert text.startswith("blog/models.py cannot be written: ")
    assert expected in text


def test_the_signature_of_a_file_changes_with_its_size(tmp_path: Path) -> None:
    path = target(tmp_path)
    first = file_signature(path)
    assert first is not None
    path.write_text("a longer text\n", encoding="utf-8")
    assert file_signature(path) != first
    assert file_signature(tmp_path / "missing.py") is None


def test_the_content_hash_depends_on_the_bytes_only(tmp_path: Path) -> None:
    path = target(tmp_path)
    first = file_hash(path)
    assert first == content_hash(b"old\n")
    os.utime(path, (1, 1))
    assert file_hash(path) == first
    path.write_text("new\n", encoding="utf-8")
    assert file_hash(path) != first
    assert file_hash(tmp_path / "missing.py") is None
    assert file_hash(tmp_path) is None
