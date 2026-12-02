# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Imports that change when a module moves: relative imports, `from package import module` and the imports inside the moved file."""

from __future__ import annotations

import pytest

from fachwerk_mcp.code.import_edits import (
    module_parts,
    relative_spec,
    resolve_from,
    rewrite_importer,
    rewrite_moved,
)

PACKAGE = ["pkg"]
OLD = ["pkg", "b"]


def test_module_parts_drop_the_suffix() -> None:
    assert module_parts("blog/models.py") == ["blog", "models"]
    assert module_parts("top.py") == ["top"]


@pytest.mark.parametrize(
    "target",
    [["pkg", "x"], ["pkg", "sub", "y"], ["pkg"], ["pkg", "other", "z"]],
)
def test_resolve_and_spec_are_inverse(target: list[str]) -> None:
    package = ["pkg", "sub"]
    spec = relative_spec(package, target)
    assert spec is not None
    level = len(spec) - len(spec.lstrip("."))
    assert resolve_from(package, level, spec.lstrip(".") or None) == target


def test_no_common_folder_has_no_relative_form() -> None:
    assert relative_spec(["pkg"], ["other", "x"]) is None
    assert resolve_from(["pkg"], 3, "x") is None


def test_a_top_level_file_can_name_a_top_level_module_relatively() -> None:
    assert relative_spec([], ["x"]) == ".x"


def test_resolve_from_with_level_zero_is_absolute() -> None:
    assert resolve_from(["pkg"], 0, "a.b") == ["a", "b"]
    assert resolve_from(["pkg", "sub"], 1, None) == ["pkg", "sub"]
    assert resolve_from(["pkg", "sub"], 2, "x") == ["pkg", "x"]


# Rewriting the importers of a moved module


def test_a_relative_import_follows_the_module_into_a_subfolder() -> None:
    result = rewrite_importer(
        "from .b import f\n\nVALUE = f()\n", PACKAGE, OLD, ["pkg", "sub", "b"]
    )
    assert result == "from .sub.b import f\n\nVALUE = f()\n"


def test_a_relative_import_follows_a_rename() -> None:
    result = rewrite_importer(
        "from .b import (f,\n    g)\n", PACKAGE, OLD, ["pkg", "c"]
    )
    assert result == "from .c import (f,\n    g)\n"


def test_from_dot_import_module_keeps_the_name_of_the_module() -> None:
    assert (
        rewrite_importer("from . import b\n", PACKAGE, OLD, ["pkg", "sub", "b"])
        == "from .sub import b\n"
    )
    assert (
        rewrite_importer("from . import b\n", PACKAGE, OLD, ["pkg", "sub", "c"])
        == "from .sub import c as b\n"
    )


def test_an_alias_is_kept() -> None:
    result = rewrite_importer(
        "from . import b as bee\n", PACKAGE, OLD, ["pkg", "sub", "b"]
    )
    assert result == "from .sub import b as bee\n"


def test_an_absolute_import_follows_the_module_across_packages() -> None:
    source = "from pkg import b\n"
    assert (
        rewrite_importer(source, ["app"], OLD, ["other", "b"])
        == "from other import b\n"
    )
    assert rewrite_importer(source, ["app"], OLD, ["b"]) == "import b\n"
    assert (
        rewrite_importer(source, ["app"], OLD, ["other", "c"])
        == "from other import c as b\n"
    )


def test_an_indented_import_keeps_its_indentation_and_line_end() -> None:
    source = "def f():\n    from pkg import b\n    return b"
    result = rewrite_importer(source, ["app"], OLD, ["other", "b"])
    assert result == "def f():\n    from other import b\n    return b"


def test_a_statement_with_several_names_is_left_alone() -> None:
    source = "from . import b, c\n"
    assert rewrite_importer(source, PACKAGE, OLD, ["pkg", "sub", "b"]) == source


def test_a_multi_line_statement_of_the_module_import_form_is_left_alone() -> None:
    source = "from pkg import (\n    b,\n)\n"
    assert rewrite_importer(source, ["app"], OLD, ["other", "b"]) == source


def test_other_imports_stay() -> None:
    source = "from .c import g\nimport os\n"
    assert rewrite_importer(source, PACKAGE, OLD, ["pkg", "sub", "b"]) == source


def test_a_relative_import_above_the_project_is_left_alone() -> None:
    source = "from ... import b\n"
    assert rewrite_importer(source, PACKAGE, OLD, ["pkg", "sub", "b"]) == source


def test_a_syntax_error_returns_the_source_unchanged() -> None:
    source = "from .b import (\n"
    assert rewrite_importer(source, PACKAGE, OLD, ["pkg", "c"]) == source


def test_an_empty_source_stays_empty() -> None:
    assert rewrite_importer("", PACKAGE, OLD, ["pkg", "c"]) == ""
    assert rewrite_moved("", OLD, ["pkg", "sub", "b"]) == ""


def test_crlf_line_ends_survive() -> None:
    result = rewrite_importer(
        "from .b import f\r\nX = 1\r\n", PACKAGE, OLD, ["pkg", "c"]
    )
    assert result == "from .c import f\r\nX = 1\r\n"


def test_a_head_of_another_shape_is_not_rewritten() -> None:
    source = "from .b \\\n    import f\n"
    assert rewrite_importer(source, PACKAGE, OLD, ["pkg", "c"]) == source


def test_unicode_around_the_import_is_kept() -> None:
    source = "# Grüße ☃\nfrom .b import f  # Kommentar ä\n"
    result = rewrite_importer(source, PACKAGE, OLD, ["pkg", "c"])
    assert result == "# Grüße ☃\nfrom .c import f  # Kommentar ä\n"


# the moved file


def test_relative_imports_point_at_the_same_modules() -> None:
    source = "from .c import g\nfrom . import d\n"
    result = rewrite_moved(source, OLD, ["pkg", "sub", "b"])
    assert result == "from ..c import g\nfrom .. import d\n"


def test_a_move_out_of_the_package_uses_absolute_names() -> None:
    assert (
        rewrite_moved("from .c import g\n", OLD, ["other", "b"])
        == "from pkg.c import g\n"
    )


def test_a_rename_in_the_same_folder_changes_nothing() -> None:
    source = "from .c import g\n"
    assert rewrite_moved(source, OLD, ["pkg", "x"]) == source


def test_absolute_imports_in_the_moved_file_stay() -> None:
    source = "import os\nfrom pkg.c import g\n"
    assert rewrite_moved(source, OLD, ["pkg", "sub", "b"]) == source


def test_moving_a_file_out_of_a_subfolder_removes_a_dot() -> None:
    result = rewrite_moved("from ..c import g\n", ["pkg", "sub", "b"], ["pkg", "b"])
    assert result == "from .c import g\n"


def test_a_syntax_error_in_the_moved_file_returns_it_unchanged() -> None:
    source = "from .c import (\n"
    assert rewrite_moved(source, OLD, ["pkg", "sub", "b"]) == source
