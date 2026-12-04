# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The search and read tools: `grep`, `read_file` and `find_strings`, and the file selection they share."""

# pylint: disable=protected-access  # the file selection helpers are tested directly

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import ToolError
from tests.support.projects import write_files
from tests.toolbox.support_reading import (
    CODEPROJ,
    CORPUS,
    SAMPLE_MODULE,
    copy_project,
    error_text,
    make_box,
    project_box,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.toolbox.support_reading import ReadingBox


@pytest.fixture
def sample(tmp_path: Path) -> ReadingBox:
    """Build a project with one module."""
    return project_box(tmp_path / "proj", {"sample.py": SAMPLE_MODULE})


@pytest.fixture
def blog(tmp_path: Path) -> ReadingBox:
    """Copy the sample blog project."""
    return copy_project(CODEPROJ, tmp_path / "proj")


# -- grep
def test_grep_groups_hits_by_the_definition_they_are_in(blog: ReadingBox) -> None:
    text = blog.grep("published")
    assert "in published_titles function L6-9" in text
    assert "in Article.publish method L32-35" in text
    both = blog.grep("slugify_title")
    assert both.index("blog/services.py") < both.index("blog/test_services.py"), both


def test_grep_takes_several_paths_and_names_unknown_ones(blog: ReadingBox) -> None:
    text = blog.grep("published", path="blog/models.py, blog/services.py")
    assert "== blog/models.py" in text
    assert "== blog/services.py" in text
    assert error_text(lambda: blog.grep("published", path="blog,gone")) == (
        "This path does not exist: gone."
    )
    assert "files matching *.py searched under blog" in blog.grep(
        "no_such_name_xyz", path="blog"
    )


def test_grep_merges_overlapping_context(sample: ReadingBox) -> None:
    write_files(sample.root, {"near.py": "a = 1\nhit_one = 2\nhit_two = 3\nb = 4\n"})
    text = sample.grep("hit_", path="near.py", context=2)
    for line in ("1- a = 1", "2: hit_one = 2", "3: hit_two = 3", "4- b = 4"):
        assert text.count(line) == 1, text


def test_grep_shows_no_bare_heads_past_the_file_limit(sample: ReadingBox) -> None:
    body = "".join(f"def f{i}():\n    return 'needle'\n\n\n" for i in range(12))
    write_files(sample.root, {"many.py": body})
    text = sample.grep("needle", path="many.py")
    assert "in f9 function" in text
    assert "in f10 function" not in text
    assert "+2 more hits in this file" in text


def test_grep_only_code_leaves_out_comments_and_strings(sample: ReadingBox) -> None:
    write_files(
        sample.root,
        {
            "notes.py": '# plugin comment\nx = "plugin text"\ny = plugin_call(1)\n"""plugin\nin a docstring"""\n',
        },
    )
    sample.index.refresh("notes.py")
    assert "4 hits" in sample.grep("plugin", path="notes.py")
    code = sample.grep("plugin", path="notes.py", only_code=True)
    assert "1 hits" in code
    assert "plugin_call" in code
    assert "comment" not in code


def test_grep_multiline_patterns_span_lines(sample: ReadingBox) -> None:
    answer = sample.grep(
        r"@overload\ndef put\(item: int\)",
        path="sample.py",
        multiline=True,
    )
    assert "1 hits" in answer
    assert "@overload" in answer
    assert "def put(item: int)" in answer
    assert "No hits" in sample.grep(r"@overload\ndef put", path="sample.py")


def test_grep_context_before_and_after_are_separate(sample: ReadingBox) -> None:
    answer = sample.grep("class Crate", path="sample.py", before=2, after=0)
    found = [line for line in answer.splitlines() if re.match(r"    \d+[:-] ", line)]
    assert len(found) == 3, answer
    assert found[-1].startswith("    30: class Crate"), answer


def test_grep_ignore_case_and_an_invalid_pattern(sample: ReadingBox) -> None:
    assert "No hits" in sample.grep("BOX", path="sample.py")
    assert "class Box" in sample.grep("BOX", path="sample.py", ignore_case=True)
    text = error_text(lambda: sample.grep("(unclosed"))
    assert text.startswith("The search pattern is invalid: ")
    assert "protect special characters like ( or [ with a backslash" in text


def test_grep_exclude_glob_and_several_globs(sample: ReadingBox) -> None:
    write_files(sample.root, {"data.txt": "LIMIT = 1\n", "page.html": "LIMIT\n"})
    both = sample.grep("LIMIT", glob="*.txt, *.html")
    assert "data.txt" in both
    assert "page.html" in both
    only_html = sample.grep("LIMIT", glob="*", exclude_glob="*.txt, *.py")
    assert "page.html" in only_html
    assert "data.txt" not in only_html
    assert "sample.py" not in only_html


def test_grep_leaves_out_files_that_git_ignores(sample: ReadingBox) -> None:
    write_files(sample.root, {"ignored/x.py": "LIMIT = 5\n"})
    sample.repository = True
    sample.ignored = ("ignored",)
    answer = sample.grep("LIMIT")
    assert "sample.py" in answer
    assert "ignored/x.py" not in answer
    sample.repository = False
    assert "ignored/x.py" in sample.grep("LIMIT")


def test_grep_long_lines_are_marked_and_the_answer_shrinks_but_is_never_empty(
    sample: ReadingBox,
) -> None:
    write_files(sample.root, {"wide.py": "needle = '" + "x" * 400 + "'\n"})
    assert "… [+" in sample.grep("needle", path="wide.py")
    write_files(
        sample.root,
        {
            "many.py": "".join(
                f"def f{i}():\n    return 'needle {i}'\n" for i in range(300)
            )
        },
    )
    sample.index.refresh("many.py")
    small = sample.grep("needle", path="many.py", context=3, max_chars=1500)
    assert len(small) <= 1700
    assert "300 hits in 1 files" in small
    assert "f0" in small
    assert len(sample.grep("needle", path="many.py", max_chars=30000)) > len(small)


def test_a_secret_file_is_not_found_by_a_search(sample: ReadingBox) -> None:
    write_files(
        sample.root,
        {".env": "API_KEY=abc\n", "credentials.json": '{"password": "hunter2"}\n'},
    )
    sample.index.build()
    assert "API_KEY" not in sample.grep("API_KEY", glob="*")
    assert "hunter2" not in sample.grep("hunter2", glob="*")


def test_grep_finds_a_constant_with_its_function_in_a_script_collection(
    tmp_path: Path,
) -> None:
    box = copy_project(CORPUS / "scripts", tmp_path / "proj")
    text = box.grep("LIMIT", "")
    assert "report.py" in text
    assert "sizes function" in text


def test_grep_names_the_definition_around_a_hit_in_a_django_layout(
    tmp_path: Path,
) -> None:
    box = copy_project(CORPUS / "django_site", tmp_path / "proj")
    assert "Product.price_text method" in box.grep("price_cents", "")


# -- the file selection
def test_search_files_follows_globs_excludes_secrets_and_git(
    sample: ReadingBox,
) -> None:
    write_files(
        sample.root,
        {
            "a/one.py": "X = 1\n",
            "a/two.txt": "X\n",
            ".env": "K=1\n",
            "b/three.py": "X\n",
        },
    )
    assert sample._search_files(["."], "*.py", "") == [
        "sample.py",
        "a/one.py",
        "b/three.py",
    ]
    assert sample._search_files(["a"], "*", "*.txt") == ["a/one.py"]
    assert sample._search_files(["a", "b"], "*.py,*.txt", "") == [
        "a/one.py",
        "a/two.txt",
        "b/three.py",
    ]
    assert ".env" not in sample._search_files(["."], "*", "")
    sample.repository = True
    sample.ignored = ("b",)
    assert "b/three.py" not in sample._search_files(["."], "*.py", "")


def test_unignored_is_none_without_a_repository(sample: ReadingBox) -> None:
    assert sample._unignored() is None
    sample.repository = True
    assert sample._unignored() == {"sample.py", "pyproject.toml"}


# -- read_file
def test_read_file_cuts_changelogs_and_gives_the_outline_of_big_python_files(
    blog: ReadingBox,
) -> None:
    text = blog.read_file("docs/CHANGELOG.md")
    assert "at most 40 lines per call" in text
    assert "entry 60" not in text
    big = "\n".join(f"def f{i}():\n    return {i}\n" for i in range(100))
    write_files(blog.root, {"big.py": big})
    blog.index.build()
    structure = blog.read_file("big.py")
    assert "big.py has 299 lines, so only the structure." in structure
    assert "Module head:" in structure
    assert "[read_symbol reads one definition" in structure
    assert "5: " in blog.read_file("big.py", 1, 10)
    assert blog.reads["big.py"]


def test_read_file_counts_from_the_end_and_says_where_it_stopped(
    sample: ReadingBox,
) -> None:
    write_files(
        sample.root, {"hundred.txt": "".join(f"line {i}\n" for i in range(1, 101))}
    )
    tail = sample.read_file("hundred.txt", offset=-3)
    assert tail.splitlines() == ["98: line 98", "99: line 99", "100: line 100"]
    window = sample.read_file("hundred.txt", offset=10, limit=2)
    assert "11: line 11" in window
    assert "continue with offset=12" in window
    assert "[100 lines in total, the output ends at line 11" in window
    past = sample.read_file("hundred.txt", offset=99, limit=50)
    assert "shown to the end" in past
    with pytest.raises(ToolError) as caught:
        sample.read_file("hundred.txt", offset=500)
    assert "offset=-50" in str(caught.value)
    assert "has only 100 lines" in str(caught.value)


def test_read_file_names_an_empty_file_and_obeys_max_chars(sample: ReadingBox) -> None:
    write_files(sample.root, {"empty.txt": ""})
    assert sample.read_file("empty.txt") == "empty.txt is empty (0 lines)."
    write_files(
        sample.root, {"wide.txt": "".join(f"{'y' * 60} {i}\n" for i in range(200))}
    )
    part = sample.read_file("wide.txt", limit=200, max_chars=1000)
    assert len(part) <= 1300
    last = int(re.findall(r"ends at line (\d+)", part)[0])
    assert f"continue with offset={last + 1}" in part
    assert "(character limit, max_chars raises it)" in part
    assert part.splitlines()[0].startswith("1: ")
    assert last > 5


def test_read_file_cuts_one_very_long_line(sample: ReadingBox) -> None:
    write_files(sample.root, {"line.txt": "z" * 3000 + "\nshort\n"})
    part = sample.read_file("line.txt", max_chars=600)
    assert "… [+2403 characters]" in part.splitlines()[0]


def test_lines_are_counted_like_the_syntax_tree_does(sample: ReadingBox) -> None:
    separator = chr(0x2028)  # str.splitlines breaks here, ast does not
    write_files(sample.root, {"odd.py": f'A = "one{separator}two"\nB = 2\nC = 3\n'})
    sample.index.refresh("odd.py")
    assert "3: C = 3" in sample.read_file("odd.py", offset=3, limit=1)
    assert "C = 3" in sample.read_symbol("odd.py:C")
    assert "    3: C = 3" in sample.grep("C = 3", path="odd.py")


def test_read_file_refuses_secrets_outside_links_and_hidden_folders(
    sample: ReadingBox,
    tmp_path: Path,
) -> None:
    (tmp_path / "outside.txt").write_text("nope", encoding="utf-8")
    (sample.root / "link.txt").symlink_to(tmp_path / "outside.txt")
    write_files(
        sample.root,
        {".env": "API_KEY=abc\n", "credentials.json": '{"password": "x"}\n'},
    )
    refused = [
        "../outside.txt",
        str(tmp_path / "outside.txt"),
        "link.txt",
        ".git/config",
        ".env",
    ]
    for name in refused:
        with pytest.raises(ToolError):
            sample.read_file(name)
    text = error_text(lambda: sample.read_file("credentials.json"))
    assert "looks like a credentials file and is not read" in text
    assert "abc" not in error_text(lambda: sample.read_file(".env"))


def test_read_file_and_grep_still_read_files_that_are_not_python(
    sample: ReadingBox,
) -> None:
    (sample.root / "config.toml").write_text(
        '[tool]\nname = "demo"\n', encoding="utf-8"
    )
    (sample.root / ".env").write_text("name=hunter3\n", encoding="utf-8")
    assert 'name = "demo"' in sample.read_file("config.toml")
    assert "config.toml" in sample.grep("demo", glob="*.toml")
    assert "hunter3" not in sample.grep("hunter3", glob="*")
    assert "hunter3" not in error_text(lambda: sample.read_file(".env"))


def test_secret_files_stay_out_of_the_overview_and_the_symbol_search(
    tmp_path: Path,
) -> None:
    root = tmp_path / "proj"
    write_files(root, {"app.py": "X = 1\n", "credentials.py": "PASSWORD = 'hunter2'\n"})
    box = make_box(root, extra_protected=("credentials*.py",))
    answers = box.project_overview() + box.find_symbol("PASSWORD")
    assert "credentials.py" not in answers
    assert "hunter2" not in answers
    assert "hunter2" not in box.find_strings("hunter2")
    assert "No definition matches PASSWORD" in box.find_symbol("PASSWORD")


# -- find_strings
def test_find_strings_sql_lists_the_two_real_queries_only(sample: ReadingBox) -> None:
    report = sample.find_strings(sql=True)
    assert "SELECT id, name FROM items" in report
    assert "Query .execute()" in report
    assert "Select a plugin" not in report
    assert "items.execute" not in report
    assert "anything" not in report
    assert report.splitlines()[0] == "2 hits"


def test_find_strings_filters_the_sql_by_a_pattern(blog: ReadingBox) -> None:
    assert "SQL: SELECT a.name" in blog.find_strings(sql=True)
    only = blog.find_strings("COUNT", sql=True)
    assert "SELECT a.name" in only
    assert blog.find_strings("nomatch", sql=True) == (
        "No SQL strings or query calls found."
    )
    assert "SQL" in blog.find_strings(sql=True, path="blog/services.py")


def test_find_strings_finds_strings_not_docstrings_or_names(sample: ReadingBox) -> None:
    report = sample.find_strings("plugin")
    assert report.splitlines()[0] == "1 hits"
    assert "sample.py:46 in helper: Select a plugin from the list below" in report
    assert sample.find_strings("Sample module") == "No matching strings."
    assert sample.find_strings("sqlite3") == "No matching strings."


def test_find_strings_finds_bytes_literals_and_the_line_inside_a_string(
    sample: ReadingBox,
) -> None:
    write_files(
        sample.root,
        {"frames.py": 'EOM = b"]]>]]>"\nTEXT = """first\nsecond needle\nthird"""\n'},
    )
    sample.index.build()
    assert "Bytes: ]]>]]>" in sample.find_strings("]]>]]>")
    assert "frames.py:3 in (module level): second needle" in sample.find_strings(
        "needle"
    )


def test_find_strings_needs_a_pattern_or_sql_and_a_valid_pattern(
    sample: ReadingBox,
) -> None:
    assert sample.find_strings() == "Give a pattern or use sql=true."
    assert error_text(lambda: sample.find_strings("(")).startswith(
        "The search pattern is invalid: ",
    )


def test_find_strings_limits_the_list_and_sorts_tests_last(tmp_path: Path) -> None:
    files = {f"m{n:02d}.py": f"X = 'needle {n}'\n" for n in range(45)}
    files["test_a.py"] = "Y = 'needle test'\n"
    box = project_box(tmp_path / "proj", files)
    report = box.find_strings("needle")
    assert report.splitlines()[0] == "46 hits"
    assert "[6 more, narrow down with path or pattern]" in report
    assert "test_a.py" not in report
    assert box.find_strings("needle", path="m0").splitlines()[0] == "10 hits"


# -- files that vanish or do not parse during a call
def test_a_file_that_vanished_since_the_index_was_built_is_skipped(
    sample: ReadingBox,
) -> None:
    write_files(sample.root, {"gone.py": "X = 'needle'\n"})
    sample.index.build()
    (sample.root / "gone.py").unlink()
    assert "gone.py" not in sample.grep("needle")
    assert sample.find_strings("needle") == "No matching strings."
    assert sample.find_strings(sql=True).splitlines()[0] == "2 hits"


def test_find_strings_skips_a_file_that_does_not_parse(sample: ReadingBox) -> None:
    write_files(sample.root, {"broken.py": "X = 'needle'\ndef broken(:\n"})
    sample.index.build()
    assert sample.find_strings("needle") == "No matching strings."


def test_grep_only_code_skips_files_that_are_not_python(sample: ReadingBox) -> None:
    write_files(sample.root, {"page.html": "LIMIT\n"})
    answer = sample.grep("LIMIT", glob="*", only_code=True)
    assert "sample.py" in answer
    assert "page.html" not in answer


def test_grep_skips_a_file_that_is_not_text_and_only_code_skips_other_languages(
    sample: ReadingBox,
) -> None:
    (sample.root / "blob.bin").write_bytes(b"\xff\xfe\x00LIMIT\x80")
    write_files(sample.root, {"page.html": "LIMIT\n"})
    answer = sample.grep("LIMIT", glob="*")
    assert "sample.py" in answer
    assert "blob.bin" not in answer
    code = sample.grep("LIMIT", glob="*.html,*.py", only_code=True)
    assert "sample.py" in code
    assert "page.html" not in code


def test_search_files_matches_a_glob_with_a_slash_against_the_path(
    sample: ReadingBox,
) -> None:
    write_files(
        sample.root,
        {
            "a/one.py": "X = 1\n",
            "a/deep/two.py": "X = 2\n",
            "b/one.py": "X = 3\n",
            "top.py": "X = 4\n",
        },
    )
    assert sample._search_files(["."], "a/*.py", "") == ["a/one.py"]
    assert sorted(sample._search_files(["."], "a/**/*.py", "")) == [
        "a/deep/two.py",
        "a/one.py",
    ]
    assert sample._search_files(["."], "b/one.py", "") == ["b/one.py"]
    assert sample._search_files(["."], "one.py", "") == ["a/one.py", "b/one.py"]
    assert sorted(sample._search_files(["."], "**/*.py", "a/**")) == [
        "b/one.py",
        "sample.py",
        "top.py",
    ]
    assert "a/one.py" in sample.grep("X", glob="a/*.py")
    assert "b/one.py" not in sample.grep("X", glob="a/*.py")
