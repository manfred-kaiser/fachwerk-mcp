# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The orientation tools: `project_overview`, `list_files`, `outline`, `find_symbol`, `read_symbol` and the follow-up text of the write tools."""

# pylint: disable=protected-access  # the follow-up helpers are tested directly

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import ToolError
from fachwerk_mcp.code.toolbox.overview import listing, style_summary
from tests.support.projects import write_files
from tests.support.sources import REFERENCE_FILES
from tests.toolbox.support_reading import (
    CODEPROJ,
    SAMPLE_MODULE,
    ReadingBox,
    copy_project,
    error_text,
    make_box,
    project_box,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def sample(tmp_path: Path) -> ReadingBox:
    """Build a project with one module of variables, classes, overloads and a property."""
    return project_box(tmp_path / "proj", {"sample.py": SAMPLE_MODULE})


@pytest.fixture
def blog(tmp_path: Path) -> ReadingBox:
    """Copy the sample blog project."""
    return copy_project(CODEPROJ, tmp_path / "proj")


# -- project_overview
def test_the_overview_summarizes_size_packages_tests_and_style(
    blog: ReadingBox,
) -> None:
    text = blog.project_overview()
    assert text.startswith("Files: 10 Python files")
    assert "pyproject: codeproj 0.1.0, 1 dependencies" in text
    assert "black: line-length 88" in text
    assert "ruff: line-length 88, select " in text
    assert "Check commands from the configuration (consult them on failure): " in text
    assert "ruff check .; black --check ." in text
    assert "Packages: blog, shop" in text
    assert "Tests: 1 test files, 0 more" not in text
    assert "for example blog/test_services.py" in text
    assert "Largest files: " in text
    assert "Django" not in text
    assert "Modelle" not in text


def test_a_project_without_pyproject_or_packages_says_so(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    write_files(root, {"tool.py": "X = 1\n"})
    text = make_box(root).project_overview()
    assert "pyproject:" not in text
    assert "Packages: none (single modules)" in text


def test_entry_points_are_listed(tmp_path: Path) -> None:
    box = project_box(tmp_path / "proj", {"app.py": "X = 1\n"})
    (box.root / "pyproject.toml").write_text(
        "[project]\nname = 'p'\nversion = '2'\n[project.scripts]\ngo = 'app:main'\n",
        encoding="utf-8",
    )
    assert "Entry points: go = app:main" in box.project_overview()


def test_dynamic_dependencies_are_counted_from_their_files(sample: ReadingBox) -> None:
    root = sample.root
    (root / "requirements.in").write_text(
        "# tools\nrich>=13\n\nclick\n-r other.in\nattrs  # comment\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        "[project]\nname = 'p'\nversion = '1'\ndynamic = ['dependencies']\n"
        "[tool.hatch.metadata.hooks.requirements_txt]\nfiles = ['requirements.in']\n",
        encoding="utf-8",
    )
    assert "3 dependencies (dynamic from requirements.in)" in sample.project_overview()
    (root / "pyproject.toml").write_text(
        "[project]\nname = 'p'\nversion = '1'\ndynamic = ['dependencies']\n"
        "[tool.setuptools.dynamic]\ndependencies = {file = ['gone.txt']}\n",
        encoding="utf-8",
    )
    assert "0 dependencies (dynamic from gone.txt missing)" in sample.project_overview()
    (root / "pyproject.toml").write_text(
        "[project]\nname = 'p'\nversion = '1'\ndependencies = ['a', 'b']\n",
        encoding="utf-8",
    )
    assert "p 1, 2 dependencies\n" in sample.project_overview()


def test_test_files_are_counted_by_name_and_the_rest_is_named(
    sample: ReadingBox,
) -> None:
    write_files(
        sample.root,
        {
            f"tests/{name}": "X = 1\n"
            for name in ("test_a.py", "b_test.py", "__init__.py", "helpers.py")
        },
    )
    sample.index.build()
    assert "Tests: 2 test files, 2 more in test folders" in sample.project_overview()


def test_a_broken_pyproject_is_left_out_without_an_error(sample: ReadingBox) -> None:
    (sample.root / "pyproject.toml").write_text("[project\nname =", encoding="utf-8")
    text = sample.project_overview()
    assert text.startswith("Files: 1 Python files")
    assert "pyproject:" not in text


def test_style_summary_reads_the_tool_tables() -> None:
    tool = {
        "ruff": {
            "line-length": 100,
            "target-version": "py312",
            "lint": {"select": ["ALL"], "ignore": ["D1", "D2"]},
        },
        "black": {},
        "mypy": {"strict": True, "python_version": "3.12"},
        "pytest": {"ini_options": {"testpaths": ["tests"], "addopts": "-q"}},
    }
    summary = style_summary(tool)
    assert len(summary) == 2
    facts, commands = summary[0], summary[1]
    assert (
        'ruff: line-length 100, target py312, select ["ALL"], 2 ignored rules' in facts
    )
    assert "black: line-length 88" in facts
    assert "mypy: strict=True, python_version=3.12" in facts
    assert 'pytest: testpaths=["tests"], addopts="-q"' in facts
    assert commands.endswith("pytest; ruff check .; mypy .; black --check .")
    assert not style_summary({})
    assert "ruff: configured" in style_summary({"ruff": {}})[0]


def test_listing_marks_what_is_left_out() -> None:
    assert listing(["a", "b"], 3) == "a, b"
    assert listing(["a", "b", "c"], 2) == "a, b ..."


# -- list_files
def test_list_files_goes_deeper_and_finds_files_by_name(sample: ReadingBox) -> None:
    write_files(
        sample.root,
        {"a/b/c.py": "X = 1\n", "a/d.py": "X = 1\n", "a/notes.txt": "X = 1\n"},
    )
    flat = sample.list_files(".")
    assert "a/" in flat
    assert "a/d.py" not in flat
    everything = sample.list_files(".", depth=0)
    for name in ("a/b/c.py", "a/d.py", "a/notes.txt", "sample.py"):
        assert name in everything
    shallow = sample.list_files(".", depth=2)
    assert "a/d.py" in shallow
    assert "a/b/ (+1 files)" in shallow
    assert "a/b/c.py" not in shallow
    by_name = sample.list_files(".", pattern="*.py")
    assert "a/b/c.py" in by_name
    assert "notes.txt" not in by_name
    assert "No files in a matching *.md." in sample.list_files("a", pattern="*.md")
    assert sample.list_files("a", pattern="nothing*").startswith("No files in a")


def test_list_files_refuses_a_file_and_hides_hidden_and_secret_files(
    sample: ReadingBox,
) -> None:
    write_files(sample.root, {".env": "KEY=1\n", ".hidden/x.py": "X = 1\n"})
    assert sample.list_files("sample.py") == "sample.py is not a folder."
    assert ".env" not in sample.list_files(".")
    assert ".env" not in sample.list_files(".", depth=0)
    with pytest.raises(ToolError):
        sample.list_files("../")


def test_list_files_leaves_out_what_git_ignores(sample: ReadingBox) -> None:
    write_files(
        sample.root,
        {"build_out/x.py": "X = 1\n", "run.log": "x\n", "kept/y.py": "X = 1\n"},
    )
    sample.repository = True
    sample.ignored = ("build_out", "*.log")
    flat = sample.list_files(".")
    assert "kept/" in flat
    assert "build_out" not in flat
    assert "run.log" not in flat
    assert "build_out" not in sample.list_files(".", depth=0)
    sample.repository = False
    assert "build_out/" in sample.list_files(".")


def test_a_long_listing_is_cut_and_says_how_to_go_on(sample: ReadingBox) -> None:
    write_files(sample.root, {f"many/file_{n:03d}.txt": "x\n" for n in range(200)})
    text = sample.list_files("many", depth=0, max_chars=1000)
    assert len(text) <= 1100
    assert "[152 more of 200; give a narrower path, pattern or max_chars]" in text
    flat = sample.list_files("many", max_chars=1000)
    assert "[Output shortened, " in flat


# -- outline
def test_outline_depth_scope_and_variables(sample: ReadingBox) -> None:
    top = sample.outline("sample.py", depth=0)
    assert "class Box" in top
    assert "method grow" not in top
    assert "Variables: LIMIT (L6)" in top
    full = sample.outline("sample.py")
    assert "method grow" in full
    assert "Variables: size (L15), label (L16)" in full
    only_box = sample.outline("sample.py:Box")
    assert "method grow" in only_box
    assert "Crate" not in only_box
    missing = sample.outline("sample.py:Nope")
    assert missing.startswith("Nope is not a definition in sample.py. Top level: Box, ")


def test_a_long_outline_continues_where_it_stopped(sample: ReadingBox) -> None:
    body = "\n".join(
        f"def f{i}(a: int, b: int) -> int:\n    return a + b + {i}\n"
        for i in range(120)
    )
    write_files(sample.root, {"big.py": body})
    sample.index.refresh("big.py")
    cut = "Outline cut off after"
    text = sample.outline("big.py", max_chars=1500)
    assert cut in text
    names: set[str] = set()
    for _ in range(20):
        names |= {
            line.split()[2].split("(")[0]
            for line in text.splitlines()
            if line.startswith("L")
        }
        if cut not in text:
            break
        resume = text.splitlines()[-1].split("outline big.py:")[1].split("-")[0]
        text = sample.outline(f"big.py:{resume}-", max_chars=1500)
    assert names == {f"f{i}" for i in range(120)}


def test_outline_of_a_file_shows_imports_and_importers(blog: ReadingBox) -> None:
    text = blog.outline("blog/models.py")
    assert text.startswith("# blog/models.py (")
    assert "L37-41 method headline(self, width: int=40) -> str" in text
    assert "imported by 1 files: blog/services.py" in text
    assert "imports from the project: " in blog.outline("blog/services.py")


def test_outline_of_a_folder_and_of_several_paths(blog: ReadingBox) -> None:
    folder = blog.outline("blog")
    assert "blog/models.py  " in folder
    assert " lines  Author, Article, Comment" in folder
    assert blog.outline("blog/templates") == "No Python files under blog/templates."
    both = blog.outline("blog/models.py, blog/views.py")
    assert "# blog/models.py" in both
    assert "# blog/views.py" in both


def test_outline_refuses_other_files_and_paths_outside(sample: ReadingBox) -> None:
    write_files(sample.root, {"README.md": "# Title\n\nText\n"})
    assert "outline only outlines Python files" in sample.outline("README.md")
    with pytest.raises(ToolError):
        sample.outline("../x")


def test_outline_names_a_file_that_does_not_parse(sample: ReadingBox) -> None:
    write_files(sample.root, {"broken.py": "def broken(:\n"})
    sample.index.refresh("broken.py")
    assert sample.outline("broken.py").startswith("broken.py: ")


# -- find_symbol
def test_find_symbol_suffix_absolute_and_slash_patterns(sample: ReadingBox) -> None:
    assert "Box.grow" in sample.find_symbol("Box/grow")
    assert "Crate.grow" not in sample.find_symbol("Box.grow")
    assert "Crate.grow" in sample.find_symbol("grow")
    assert "function helper" in sample.find_symbol("/helper")
    assert "No definition" in sample.find_symbol("/grow")
    assert "method Box.grow" in sample.find_symbol("/Box/grow")


def test_find_symbol_overloads_by_ordinal(sample: ReadingBox) -> None:
    first = sample.find_symbol("put#1")
    second = sample.find_symbol("put[1]")
    assert first.count("function put") == 1
    assert second.count("function put") == 1
    assert first != second
    assert sample.find_symbol("put").count("function put") == 3


def test_find_symbol_kinds_include_and_exclude(sample: ReadingBox) -> None:
    assert "class Box" in sample.find_symbol("Box", kind="class")
    assert "variable" not in sample.find_symbol("Box", kind="!variable")
    assert "variable LIMIT" in sample.find_symbol("LIMIT")
    assert "type Pair" in sample.find_symbol("Pair", kind="type")
    with pytest.raises(ToolError):
        sample.find_symbol("Box", kind="module")


def test_find_symbol_substring_matching_and_the_limit_of_matches(
    sample: ReadingBox,
) -> None:
    assert "Crate" in sample.find_symbol("rat")
    assert "No definition matches rat. Try grep." in sample.find_symbol(
        "rat",
        substring=False,
    )
    assert "variable" not in sample.find_symbol("IMI"), "a substring lists no variables"
    many = sample.find_symbol("r", max_matches=2)
    assert sum(1 for line in many.splitlines() if line.startswith("sample.py:")) == 2
    assert "more, give a longer name, kind or max_matches]" in many
    assert sample.find_symbol("  ") == "Give a name (for example Class.method)."


def test_find_symbol_depth_and_body(sample: ReadingBox) -> None:
    listing_ = sample.find_symbol("Box", kind="class", depth=1)
    assert "  sample.py:" in listing_
    assert "method Box.grow" in listing_
    assert "variable Box.size" in listing_
    body = sample.find_symbol("helper", include_body=True)
    assert '    return "Select a plugin' in body


def test_find_symbol_cuts_a_long_body(tmp_path: Path) -> None:
    lines = "".join(f"    x{n} = {n}\n" for n in range(60))
    box = project_box(tmp_path / "proj", {"long.py": f"def long():\n{lines}"})
    text = box.find_symbol("long", include_body=True)
    assert "[... 21 more lines, read_symbol long.py:long]" in text
    assert "x38 = 38" in text
    assert "x39 = 39" not in text


# -- read_symbol
def test_read_symbol_reads_a_variable_in_each_form(sample: ReadingBox) -> None:
    for symbol, expected in {
        "LIMIT": "LIMIT = 10",
        "NAME": 'NAME: str = "x"',
        "SECOND": "FIRST, SECOND = 1, 2",
        "Pair": "type Pair = tuple[int, int]",
        "Box.size": "size = 3",
        "Box.label": 'label: str = "box"',
    }.items():
        assert expected in sample.read_symbol(symbol), symbol


def test_a_definition_wins_over_a_variable_of_the_same_name(sample: ReadingBox) -> None:
    write_files(sample.root, {"other.py": "put = 1\n"})
    sample.index.refresh("other.py")
    assert "def put" in sample.read_symbol("sample.py:put#3")
    assert "variable" in sample.find_symbol("put", substring=False)


def test_read_symbol_shows_the_header_the_source_and_facts_from_the_index(
    blog: ReadingBox,
) -> None:
    text = blog.read_symbol("Article.headline")
    assert text.startswith("# blog/models.py:37-41 method Article.headline\n")
    assert "def headline(self, width: int = 40) -> str:" in text
    assert "--- from the index ---" in text
    assert "Mentioned in 1 other files: blog/services.py" in text
    assert "Calls project code" not in text
    assert blog.reads["blog/models.py"], "what was read is counted"
    by_line = blog.read_symbol("blog/models.py:37")
    assert "Article.headline" in by_line
    assert "is ambiguous" in error_text(lambda: blog.read_symbol("__str__"))
    assert "No definition named gone." in error_text(lambda: blog.read_symbol("gone"))
    assert "Use find_symbol" in error_text(lambda: blog.read_symbol("gone"))


def test_read_symbol_of_a_class_names_bases_and_subclasses(blog: ReadingBox) -> None:
    write_files(
        blog.root,
        {
            "blog/special.py": "from blog.models import Article\n\n\nclass Special(Article):\n    pass\n"
        },
    )
    blog.index.refresh("blog/special.py")
    article = blog.read_symbol("Article")
    assert "Base classes: models.Model" in article
    assert "Subclasses (1): Special (blog/special.py)" in article
    assert "Base classes: Article (blog/models.py)" in blog.read_symbol("Special")
    view = blog.read_symbol("blog/views.py:ArticleList")
    assert "Base classes: View" in view


def test_read_symbol_follows_the_project_base_classes(blog: ReadingBox) -> None:
    write_files(
        blog.root,
        {
            "blog/special.py": '"""Special."""\n\nfrom blog.models import Article\n\n\nclass Special(Article):\n    """An article with a mark."""\n',
        },
    )
    blog.index.refresh("blog/special.py")
    text = blog.read_symbol("Special.headline")
    assert "# blog/models.py:37-41 method Article.headline" in text
    assert "inherited from Article (blog/models.py:37)" in text
    assert "No definition named" in error_text(lambda: blog.read_symbol("Special.nope"))


def test_read_symbol_explains_the_init_of_a_dataclass(blog: ReadingBox) -> None:
    write_files(
        blog.root,
        {
            "blog/point.py": '"""Points."""\n\nfrom dataclasses import dataclass\n\n\n@dataclass\nclass Point:\n    """A point."""\n\n    x: int = 0\n\n    def __post_init__(self) -> None:\n        """Check the point."""\n',
        },
    )
    blog.index.refresh("blog/point.py")
    text = error_text(lambda: blog.read_symbol("Point.__init__"))
    assert "@dataclass generates it" in text
    assert "Point.__post_init__ (blog/point.py:12)" in text


def test_called_code_is_found_by_the_class_and_not_by_the_name_alone(
    blog: ReadingBox,
) -> None:
    write_files(
        blog.root,
        {
            "blog/feed.py": '"""Feeds."""\n\n\nclass Feed:\n    """A feed."""\n\n    def _clean(self, text: str) -> str:\n        """Strip."""\n        return text.strip()\n\n\nclass News(Feed):\n    """News."""\n\n    def render(self, text: str) -> str:\n        """Render."""\n        return self._clean(text)\n',
            "blog/test_feed.py": '"""Tests."""\n\n\ndef _clean(text: str) -> str:\n    """Helper."""\n    return text\n',
        },
    )
    blog.index.build()
    text = blog.read_symbol("News.render")
    assert "Calls project code: Feed._clean (blog/feed.py:7)" in text
    assert "test_feed.py" not in text
    service = blog.read_symbol("published_titles")
    assert "Calls project code: " in service or "Mentioned in" in service


def test_a_method_names_what_it_overrides_and_where_it_is_overridden(
    sample: ReadingBox,
) -> None:
    box_grow = sample.read_symbol("Box.grow")
    assert "Overridden in: Crate.grow (sample.py)" in box_grow
    crate_grow = sample.read_symbol("Crate.grow")
    assert "Overrides: Box.grow (sample.py)" in crate_grow


def test_several_definitions_are_read_with_one_error_line_for_a_missing_one(
    sample: ReadingBox,
) -> None:
    text = sample.read_symbol("LIMIT, Box.grow, gone")
    assert "LIMIT = 10" in text
    assert "def grow" in text
    assert "gone: No definition named gone." in text
    assert "\n\n" in text


def test_a_long_definition_is_read_around_the_requested_line(tmp_path: Path) -> None:
    body = "".join(f"    x{n} = {n}\n" for n in range(1, 301))
    box = project_box(tmp_path / "proj", {"long.py": f"def long():\n{body}"})
    text = box.read_symbol("long.py:150")
    assert (
        "# The definition has 301 lines; shown: the beginning and lines 90-210 around line 150."
        in text
    )
    assert "# [... lines 7-89 omitted ...]" in text
    assert "# [... lines 211-301 omitted ...]" in text
    assert "x149 = 149" in text
    assert "x6 = 6" not in text


def test_a_very_long_definition_is_cut_at_the_cap(tmp_path: Path) -> None:
    body = "".join(f"    x{n} = {n}\n" for n in range(1, 501))
    box = project_box(tmp_path / "proj", {"long.py": f"def long():\n{body}"})
    text = box.read_symbol("long")
    assert (
        "[cut at 400 lines, the definition ends at line 501; read the rest with read_file offset and limit]"
        in text
    )
    assert "x399 = 399" in text
    assert "x400 = 400" not in text


def test_context_lines_are_added_around_the_definition(sample: ReadingBox) -> None:
    plain = sample.read_symbol("Box.grow")
    wider = sample.read_symbol("Box.grow", context=2)
    assert "# sample.py:18-19 method Box.grow" in plain
    assert wider.count("\n") > plain.count("\n")
    assert 'label: str = "box"' in wider


def test_the_names_of_a_list_are_capped(sample: ReadingBox) -> None:
    text = sample.read_symbol("LIMIT, NAME, FIRST, SECOND, Pair, Box")
    assert "type Pair" in text
    assert "class Box" not in text, "only the first five names are read"


# -- the follow-up text
def test_changed_units_names_definitions_that_changed_and_added_ones() -> None:
    before = (
        "def a():\n    return 1\n\n\nclass C:\n    def m(self):\n        return 1\n"
    )
    after = "def a():\n    return 2\n\n\nclass C:\n    def m(self):\n        return 1\n\n    def n(self):\n        return 3\n"
    assert ReadingBox.changed_units("x.py", before, after) == [
        ("x.py", "a"),
        ("x.py", "C.n"),
    ]
    assert ReadingBox.changed_units("x.py", "def broken(:\n", after) == []
    assert ReadingBox.changed_units("x.py", before, before) == []


def test_the_follow_up_names_only_the_uses_of_that_definition(tmp_path: Path) -> None:
    box = project_box(
        tmp_path / "proj",
        {
            **REFERENCE_FILES,
            "pytest.ini": "[pytest]\n",
            "tests/test_user.py": "from pkg.core import probe\n\n\ndef test_probe():\n    assert probe(1) == 1\n",
        },
    )
    text = box.follow_up([("pkg/core.py", "probe")])
    assert text.startswith(
        "Consequences (from the index, assigned to the definition, not type-checked):\n",
    )
    assert "Used in: " in text
    assert "pkg/user.py:8 (one)" in text
    assert "pkg/unrelated.py" not in text  # has its own `probe`
    assert (
        "Tests: tests/test_user.py::test_probe. Run: pytest tests/test_user.py" in text
    )


def test_the_follow_up_names_the_overrides_of_a_method_and_labels_several_units(
    tmp_path: Path,
) -> None:
    box = project_box(tmp_path / "proj", REFERENCE_FILES)
    text = box.follow_up(
        [("pkg/core.py", "Base.report"), ("pkg/core.py", "Child.report")]
    )
    assert "report: Overridden in: Child.report (pkg/core.py)" in text
    assert "report: Overrides: Base.report (pkg/core.py)" in text


def test_the_follow_up_is_empty_without_consequences_and_is_capped(
    tmp_path: Path,
) -> None:
    box = project_box(
        tmp_path / "proj",
        {
            "a.py": "def lonely_function():\n    return 1\n\n\ndef __dunder__():\n    return 2\n",
            **REFERENCE_FILES,
        },
    )
    assert box.follow_up([("a.py", "lonely_function")]) == ""
    assert box.follow_up([("a.py", "__dunder__")]) == ""
    assert box.follow_up([("a.py", "gone")]) == ""
    assert box.follow_up([]) == ""
    capped = box.follow_up(
        [("pkg/core.py", "Base.report")] * 3 + [("pkg/core.py", "probe")]
    )
    assert len(capped) <= 600 + len(
        "Consequences (from the index, assigned to the definition, not type-checked):\n"
    )


def test_the_follow_up_runs_the_manage_py_test_runner_by_module(
    blog: ReadingBox,
) -> None:
    write_files(
        blog.root,
        {
            "blog/test_views.py": "from blog.services import slugify_title\n\n\ndef test_slug():\n    assert slugify_title('A b') == 'a-b'\n",
        },
    )
    blog.index.build()
    text = blog.follow_up([("blog/services.py", "slugify_title")])
    assert (
        "Tests: blog/test_services.py::test_slugify_title, blog/test_views.py::test_slug. Run: python manage.py test blog.test_services"
        in text
    )


# -- the index facts under a definition
def test_read_symbol_names_the_tests_that_mention_a_definition(
    blog: ReadingBox,
) -> None:
    text = blog.read_symbol("slugify_title")
    assert "Tests that mention it: blog/test_services.py" in text


def test_calls_are_resolved_by_file_import_and_a_unique_name(tmp_path: Path) -> None:
    box = project_box(
        tmp_path / "proj",
        {
            "lib.py": "def imported_helper():\n    return 1\n",
            "unique.py": "def unique_helper():\n    return 2\n",
            "twins_a.py": "def twin():\n    return 3\n",
            "twins_b.py": "def twin():\n    return 4\n",
            "app.py": (
                "from lib import imported_helper\n\n\n"
                "def local_helper():\n    return 0\n\n\n"
                "def run():\n"
                "    imported_helper()\n    unique_helper()\n    twin()\n    local_helper()\n    len([])\n"
            ),
        },
    )
    text = box.read_symbol("app.py:run")
    assert "Calls project code: " in text
    called = text.split("Calls project code: ")[1].splitlines()[0]
    assert "imported_helper (lib.py:1)" in called
    assert "unique_helper (unique.py:1)" in called
    assert "local_helper (app.py:4)" in called
    assert "twin" not in called, "two definitions of the name: not clear"
    assert "len" not in called


def test_a_self_call_follows_the_base_classes_and_a_plain_function_has_no_self(
    tmp_path: Path,
) -> None:
    box = project_box(
        tmp_path / "proj",
        {
            "m.py": (
                "class Base:\n    def step(self):\n        return 1\n\n\n"
                "class Leaf(Base):\n    def go(self):\n        return self.step() + self.gone()\n\n\n"
                "def free(self):\n    return self.step()\n"
            ),
        },
    )
    assert "Calls project code: Base.step (m.py:2)" in box.read_symbol("Leaf.go")
    assert "Calls project code" not in box.read_symbol("free")


def test_a_definition_that_cannot_be_parsed_alone_has_no_called_code(
    blog: ReadingBox,
) -> None:
    sym = blog._symbol("blog/services.py", "published_titles")
    assert sym is not None
    assert blog._called_project_code("blog/services.py", sym, "def broken(:\n") == []
