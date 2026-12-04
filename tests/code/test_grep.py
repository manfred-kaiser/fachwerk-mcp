# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Search with context: only in code, over several lines, grouped by definition, and output that shrinks in steps."""

from __future__ import annotations

import re

import pytest

from fachwerk_mcp.code.grep import (
    MAX_MULTILINE_HITS,
    Caps,
    FileHits,
    find_hits,
    glob_matches,
    graded,
    non_code_spans,
    render,
    shorten,
    split_globs,
)
from fachwerk_mcp.code.index import analyse_source
from fachwerk_mcp.code.search import source_lines

SAMPLE = """\
class Box:
    def grow(self) -> int:
        return 1


@overload
def put(item: int) -> int: ...
@overload
def put(item: str) -> str: ...


class Crate(Box):
    def grow(self) -> int:
        return 2
"""


def hits_of(
    text: str,
    pattern: str,
    *,
    multiline: bool = False,
    only_code: bool = False,
) -> list[tuple[int, int]]:
    regex = re.compile(pattern, re.DOTALL if multiline else 0)
    return find_hits(
        source_lines(text), regex, multiline=multiline, only_code=only_code
    )


def grep(
    text: str,
    pattern: str,
    *,
    limit: int = 8000,
    context: tuple[int, int] = (0, 0),
    only_code: bool = False,
    multiline: bool = False,
    rel: str = "mod.py",
) -> str:
    """Do what the `grep` tool does on one file."""
    lines = source_lines(text)
    symbols = analyse_source(text, rel)["symbols"]
    found = {
        rel: FileHits(
            lines, hits_of(text, pattern, multiline=multiline, only_code=only_code)
        )
    }
    return graded(found, [rel], lambda _rel: symbols, limit, context)


def test_only_code_leaves_out_comments_and_strings() -> None:
    text = '# plugin comment\nx = "plugin text"\ny = plugin_call(1)\n"""plugin\nin a docstring"""\n'
    assert hits_of(text, "plugin") == [(1, 1), (2, 2), (3, 3), (4, 4)]
    assert hits_of(text, "plugin", only_code=True) == [(3, 3)]
    answer = grep(text, "plugin", only_code=True)
    assert answer.splitlines()[0] == "1 hits in 1 files"
    assert "y = plugin_call(1)" in answer
    assert "comment" not in answer


def test_the_text_parts_of_an_f_string_are_not_code_but_the_expressions_are() -> None:
    text = 'x = f"plugin {plugin}"\n'
    assert hits_of(text, "plugin", only_code=True) == [(1, 1)]
    assert not hits_of(text, "plugin {", only_code=True)


def test_a_file_that_cannot_be_tokenized_counts_everything_as_code() -> None:
    text = 'x = """open\nplugin\n'
    assert not non_code_spans(text)
    assert hits_of(text, "plugin", only_code=True) == [(2, 2)]


def test_multiline_patterns_span_lines() -> None:
    assert hits_of(SAMPLE, r"@overload\ndef put\(item: int\)", multiline=True) == [
        (6, 7)
    ]
    assert not hits_of(SAMPLE, r"@overload\ndef put")
    answer = grep(SAMPLE, r"@overload\ndef put\(item: int\)", multiline=True)
    assert answer.startswith("1 hits in 1 files")
    assert "    6: @overload" in answer
    assert "    7: def put(item: int)" in answer


def test_multiline_hits_are_capped() -> None:
    text = "x\n" * (MAX_MULTILINE_HITS + 50)
    assert len(hits_of(text, "x", multiline=True)) == MAX_MULTILINE_HITS


def test_one_hit_per_line() -> None:
    assert hits_of("a a a\nb\na\n", "a") == [(1, 1), (3, 3)]


def test_hits_are_grouped_by_the_definition_they_are_in() -> None:
    answer = grep(SAMPLE, "return")
    assert "== mod.py (2 hits)" in answer
    assert "  in Box.grow method L2-3" in answer
    assert "  in Crate.grow method L13-14" in answer
    assert "(module level)" not in answer
    assert "  in (module level)" in grep(SAMPLE + "X = needle\n", "needle")


def test_context_before_and_after_are_separate() -> None:
    answer = grep(SAMPLE, "class Crate", context=(2, 0))
    rows = [line for line in answer.splitlines() if re.match(r"    \d+[:-] ", line)]
    assert len(rows) == 3, answer
    assert rows[-1].startswith("    12: class Crate")
    assert rows[0].startswith("    10- ")
    after = grep(SAMPLE, "class Crate", context=(0, 1))
    assert [
        line.split()[0]
        for line in after.splitlines()
        if re.match(r"    \d+[:-] ", line)
    ] == ["12:", "13-"]


def test_overlapping_context_is_merged_and_separate_windows_are_marked() -> None:
    text = (
        "".join(f"line {n}\n" for n in range(1, 30))
        .replace("line 5\n", "hit\n")
        .replace("line 7\n", "hit\n")
        .replace("line 20\n", "hit\n")
    )
    answer = grep(text, "hit", context=(1, 1))
    rows = [
        line.strip()
        for line in answer.splitlines()
        if re.match(r"    (\d+[:-]|--)", line)
    ]
    assert rows.count("--") == 1
    assert [row.split()[0] for row in rows if row != "--"] == [
        "4-",
        "5:",
        "6-",
        "7:",
        "8-",
        "19-",
        "20:",
        "21-",
    ]


def test_a_long_line_is_marked_as_cut() -> None:
    answer = grep("needle = '" + "x" * 400 + "'\n", "needle")
    assert "… [+" in answer
    assert shorten("short") == "short"
    assert shorten("y" * 181).endswith("… [+1 characters]")


def test_the_answer_shrinks_in_steps_but_is_never_empty() -> None:
    text = "".join(f"def f{i}():\n    return 'needle {i}'\n" for i in range(300))
    small = grep(text, "needle", context=(3, 3), limit=1500)
    assert len(small) <= 1700
    assert small.startswith("300 hits in 1 files")
    assert "f0" in small
    assert "Output reduced" in small
    big = grep(text, "needle", limit=30000)
    assert len(big) > len(small)
    assert "Output reduced" not in big
    asked = grep(text, "needle", limit=30000, context=(1, 1))
    assert "Output reduced" not in asked


def test_a_limit_nothing_fits_into_cuts_at_a_line_break() -> None:
    text = "".join(f"def f{i}():\n    return 'needle {i}'\n" for i in range(300))
    answer = grep(text, "needle", limit=60)
    assert answer.endswith(
        "[Output cut; narrow down the pattern or the path, or raise max_chars.]"
    )
    assert answer.startswith("300 hits in 1 files")


def test_files_that_do_not_fit_are_named() -> None:
    found = {f"m{n}.py": FileHits(["needle"], [(1, 1)]) for n in range(60)}
    order = list(found)
    text = render(found, order, lambda _rel: [], Caps(0, 0, 4, 10, 5))
    assert text.startswith("60 hits in 60 files")
    assert "Not shown (narrow down): m5.py (1), m6.py (1)" in text
    assert text.endswith(" ...")
    assert "== m4.py" in text
    assert "== m5.py" not in text


def test_hits_beyond_the_caps_are_counted() -> None:
    found = {"m.py": FileHits(["needle"] * 30, [(n, n) for n in range(1, 31)])}
    text = render(found, ["m.py"], lambda _rel: [], Caps(0, 0, 4, 10, 40))
    assert "(+26 more in this definition)" in text
    assert "(+26 more hits in this file; narrow down" in text
    source = "".join(f"def f{k}():\n" + "    needle\n" * 5 for k in range(3))
    lines = source_lines(source)
    symbols = analyse_source(source, "m.py")["symbols"]
    hits = [(n, n) for n, line in enumerate(lines, start=1) if "needle" in line]
    text = render(
        {"m.py": FileHits(lines, hits)},
        ["m.py"],
        lambda _rel: symbols,
        Caps(0, 0, 4, 10, 40),
    )
    assert text.count("more in this definition") == 3
    assert "(+5 more hits in this file" in text


def test_globs() -> None:
    assert split_globs("*.py, *.html") == ["*.py", "*.html"]
    assert split_globs("") == []
    assert split_globs("  ") == []
    patterns = split_globs("*.html, docs/*")
    assert glob_matches("a/b/page.html", patterns)
    assert glob_matches("docs/readme.txt", patterns)
    assert not glob_matches("src/main.py", patterns)


def test_a_glob_with_a_slash_is_matched_against_the_path() -> None:
    assert glob_matches("docs/a.md", ["docs/*.md"])
    assert not glob_matches("docs/deep/a.md", ["docs/*.md"])
    assert not glob_matches("a/docs/a.md", ["docs/*.md"])
    assert glob_matches("src/x/y/z.py", ["src/**/*.py"])
    assert glob_matches("src/z.py", ["src/**/*.py"])
    assert glob_matches("z.py", ["**/*.py"])
    assert glob_matches("pkg/models.py", ["pkg/models.py"])
    assert glob_matches("pkg/a1.py", ["pkg/a[0-9].py"])
    assert not glob_matches("pkg/a1.py", ["pkg/a[!0-9].py"])


def test_a_glob_without_a_slash_is_matched_against_the_name_only() -> None:
    assert glob_matches("a/b/c.py", ["*.py"])
    assert glob_matches("a/b/c.py", ["c.py"])
    assert not glob_matches("a/b/c.py", ["b"])


@pytest.mark.parametrize("rel", ["a.py", "pkg/b.py"])
def test_the_file_name_is_shown_as_given(rel: str) -> None:
    assert f"== {rel} (1 hits)" in grep("needle = 1\n", "needle", rel=rel)
