# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The reading tools on the test corpus: every Python construct that tripped a tool somewhere, and one project folder of each kind (library in a `src` layout, namespace packages, monorepo, scripts)."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import ToolError
from tests.support.projects import write_files
from tests.toolbox.support_reading import CORPUS, copy_project

if TYPE_CHECKING:
    from pathlib import Path

    from tests.toolbox.support_reading import ReadingBox

CONSTRUCTS = "constructs.py"

READS = {
    "MODULE_LIMIT": "MODULE_LIMIT = 10",
    "ANNOTATED_LIMIT": "ANNOTATED_LIMIT: int = 20",
    "LONG_TEXT": "third part",
    "Pair": "type Pair = tuple[int, int]",
    "Box": "type Box[T] = list[T]",
    "double": "@with_arguments",
    "fetch": "async def fetch(url: str)",
    "outer": "def inner(value: int)",
    "Settings.limit": "limit = 5",
    "Settings.name": 'name: str = "default"',
    "Settings.secret#1": "@property",
    "Settings.secret#2": "@secret.setter",
    "Settings.make": "@staticmethod",
    "Settings.named": "@classmethod",
    "Settings.Meta": "ordering",
    "convert#1": "def convert(value: int) -> str: ...",
    "convert#2": "def convert(value: str) -> int: ...",
    "convert#3": "isinstance(value, int)",
    "limited#1": 'return "big"',
    "limited#2": 'return "small"',
    "classify": "match value:",
    "SQUARE": "lambda value",
    "walrus": "count := len(items)",
    "formatted": "{{literal}}",
    "ConfigMap": "ConfigMap = dict[str, str]",
}


@pytest.fixture
def syntax(tmp_path: Path) -> ReadingBox:
    """Copy the `syntax` corpus folder."""
    return copy_project(CORPUS / "syntax", tmp_path / "proj")


@pytest.mark.parametrize(("symbol", "wanted"), sorted(READS.items()))
def test_every_construct_can_be_read_by_its_name(
    syntax: ReadingBox,
    symbol: str,
    wanted: str,
) -> None:
    assert wanted in syntax.read_symbol(symbol)


def test_a_path_in_front_of_the_name_gives_the_same_text(syntax: ReadingBox) -> None:
    assert "limit = 5" in syntax.read_symbol(f"{CONSTRUCTS}:Settings.limit")


def test_the_ordinal_of_a_twin_selects_that_definition(syntax: ReadingBox) -> None:
    first = syntax.read_symbol("Settings.secret#1")
    second = syntax.read_symbol("Settings.secret#2")
    assert first != second
    assert "return self._secret" in first
    assert "@secret.setter" not in first
    assert "self._secret = value" in second


def test_an_ambiguous_name_offers_the_ordinals_one_by_one(syntax: ReadingBox) -> None:
    with pytest.raises(ToolError) as raised:
        syntax.read_symbol("convert")
    for ordinal in ("#1", "#2", "#3"):
        assert "convert" + ordinal in str(raised.value)
    assert "Give path:name" in str(raised.value)


def test_a_missing_definition_points_to_find_symbol(syntax: ReadingBox) -> None:
    with pytest.raises(ToolError, match="find_symbol"):
        syntax.read_symbol("it_is_not_there")


def test_find_symbol_finds_every_construct(syntax: ReadingBox) -> None:
    for name in ("double", "fetch", "classify", "SQUARE", "walrus", "ConfigMap"):
        assert name in syntax.find_symbol(name), name
    assert "type Box" in syntax.find_symbol("Box", kind="type")
    assert syntax.find_symbol("convert").count("function convert") == 3


# -- files with unusual bytes and sizes
def test_a_byte_order_mark_is_not_part_of_the_code(syntax: ReadingBox) -> None:
    original = (syntax.root / "constructs.py").read_bytes()
    (syntax.root / "bom.py").write_bytes(b"\xef\xbb\xbf" + original)
    syntax.index.build()
    assert "def classify" in syntax.read_symbol("bom.py:classify")
    assert "MODULE_LIMIT = 10" in syntax.read_symbol("bom.py:MODULE_LIMIT")


def test_crlf_line_ends_are_read_as_single_lines(syntax: ReadingBox) -> None:
    source = "def first():\r\n    return 1\r\n\r\n\r\ndef second():\r\n    return 2\r\n"
    (syntax.root / "crlf.py").write_bytes(source.encode())
    syntax.index.build()
    assert syntax.read_symbol("crlf.py:second").splitlines()[1] == "def second():"
    assert syntax.read_file("crlf.py", offset=5, limit=1) == (
        "5: def second():\n[6 lines in total, the output ends at line 5; continue with offset=6]"
    )


def test_a_very_long_line_is_cut_in_the_answer_not_in_the_file(
    syntax: ReadingBox,
) -> None:
    long_value = "x" * 20_000
    write_files(
        syntax.root,
        {
            "long_line.py": f'BLOB = "{long_value}"\n\n\ndef short() -> int:\n    return 1\n'
        },
    )
    syntax.index.build()
    assert len(syntax.read_symbol("BLOB")) < 20_000
    assert "def short" in syntax.read_symbol("short")


def test_a_large_file_is_handled_quickly(syntax: ReadingBox) -> None:
    functions = "\n\n".join(
        f"def function_{n}(value: int) -> int:\n    return value + {n}\n"
        for n in range(4000)
    )
    write_files(syntax.root, {"big.py": '"""A big module."""\n\n' + functions})
    started = time.monotonic()
    syntax.index.build()
    assert "function_3999" in syntax.read_symbol("big.py:function_3999")
    assert "function_2000" in syntax.find_symbol("function_2000", substring=False)
    assert "Outline cut off" in syntax.outline("big.py")
    assert time.monotonic() - started < 20


# -- one project folder of each kind
def test_the_overview_names_the_package_below_src(tmp_path: Path) -> None:
    box = copy_project(CORPUS / "srclib", tmp_path / "proj")
    assert "Packages: src/mathlib" in box.project_overview()


def test_modules_in_both_halves_of_a_namespace_package_are_found(
    tmp_path: Path,
) -> None:
    box = copy_project(CORPUS / "namespace", tmp_path / "proj")
    assert "pkg_a/ns/alpha.py" in box.find_symbol("alpha")
    assert "pkg_b/ns/beta.py" in box.find_symbol("beta")
    assert "function beta()" in box.outline("pkg_b/ns/beta.py")


def test_the_overview_lists_the_packages_of_both_projects_of_a_monorepo(
    tmp_path: Path,
) -> None:
    box = copy_project(CORPUS / "monorepo", tmp_path / "proj")
    assert "Packages: libs/util/util, services/api/api" in box.project_overview()


def test_scripts_without_a_package_are_indexed(tmp_path: Path) -> None:
    box = copy_project(CORPUS / "scripts", tmp_path / "proj")
    text = box.project_overview()
    assert "Packages: none" in text
    assert "2 Python files" in text


def test_the_overview_of_a_django_site_is_the_plain_one(tmp_path: Path) -> None:
    box = copy_project(CORPUS / "django_site", tmp_path / "proj")
    text = box.project_overview()
    assert "Packages: config, shop" in text
    assert "Django" not in text
    outline = box.outline("shop/models.py")
    assert "class Product(models.Model)" in outline
    assert "method price_text(self) -> str" in outline
