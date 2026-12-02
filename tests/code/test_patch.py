# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Unified diffs: reading them without trusting the counts and applying sections where their content stands."""

from __future__ import annotations

import pytest

from fachwerk_mcp.code.patch import (
    MAX_PATCH_CHARS,
    PatchError,
    apply_hunks,
    clean_path,
    created_text,
    parse_patch,
    patch_paths,
)

SERVICES_DIFF = """diff --git a/blog/services.py b/blog/services.py
--- a/blog/services.py
+++ b/blog/services.py
@@ -22,4 +22,4 @@ def count_by_author() -> list[tuple[str, int]]:

 def slugify_title(title: str) -> str:
     \"\"\"Return a simple slug of a title.\"\"\"
-    return "-".join(title.lower().split())
+    return "_".join(title.lower().split())
"""

NEW_FILE_DIFF = """diff --git a/blog/helpers.py b/blog/helpers.py
new file mode 100644
--- /dev/null
+++ b/blog/helpers.py
@@ -0,0 +1,4 @@
+\"\"\"Helpers.\"\"\"
+
+
+VALUE = 1
"""


def apply(text: str, diff: str) -> str:
    return apply_hunks(text, parse_patch("--- a/x.py\n+++ b/x.py\n" + diff)[0].hunks)


# parsing


def test_a_git_diff_with_two_files_and_a_new_file() -> None:
    patches = parse_patch(SERVICES_DIFF + NEW_FILE_DIFF)
    assert [p.path for p in patches] == ["blog/services.py", "blog/helpers.py"]
    assert not patches[0].created
    assert patches[1].created
    assert len(patches[0].hunks) == 1


def test_a_plain_diff_without_the_git_line() -> None:
    plain = (
        "--- blog/a.py\t2026-01-01\n+++ blog/a.py\t2026-01-02\n@@ -1 +1 @@\n-x\n+y\n"
        "--- blog/b.py\n+++ blog/b.py\n@@ -1 +1 @@\n-p\n+q\n"
    )
    assert [p.path for p in parse_patch(plain)] == ["blog/a.py", "blog/b.py"]


def test_the_paths_are_named_without_a_check() -> None:
    assert patch_paths(SERVICES_DIFF + NEW_FILE_DIFF) == [
        "blog/services.py",
        "blog/helpers.py",
    ]


def test_paths_of_a_deleted_file_come_from_the_old_side() -> None:
    diff = "--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
    assert patch_paths(diff) == ["gone.py"]
    patch = parse_patch(diff)[0]
    assert patch.deleted
    assert patch.path == "gone.py"


@pytest.mark.parametrize(
    "text", ["", "   \n", "hello\nworld\n", "@@ -1 +1 @@\n-a\n+b\n"]
)
def test_an_empty_text_or_one_without_a_file_is_refused(text: str) -> None:
    with pytest.raises(PatchError):
        parse_patch(text)


def test_an_empty_diff_says_so() -> None:
    with pytest.raises(PatchError, match="empty"):
        parse_patch("\n\n")


def test_a_too_large_diff_is_refused() -> None:
    with pytest.raises(PatchError, match="too large"):
        parse_patch("x" * (MAX_PATCH_CHARS + 1))


def test_a_section_that_changes_nothing_is_refused() -> None:
    with pytest.raises(PatchError, match="changes nothing"):
        parse_patch("--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n a\n b\n")


def test_wrong_counts_in_the_header_do_not_matter() -> None:
    patches = parse_patch("--- a/x.py\n+++ b/x.py\n@@ -1,9 +1,9 @@\n a\n-b\n+c\n d\n")
    assert len(patches[0].hunks[0].lines) == 4


def test_an_unreadable_section_header_and_line_are_refused() -> None:
    with pytest.raises(PatchError, match="Cannot read the section header"):
        parse_patch("--- a/x.py\n+++ b/x.py\n@@ nonsense\n-a\n+b\n")
    with pytest.raises(PatchError, match="Cannot read a line"):
        parse_patch("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\nstray text\n")


def test_binary_deleted_and_renamed_files_are_marked() -> None:
    diff = (
        "diff --git a/img.png b/img.png\nBinary files a/img.png and b/img.png differ\n"
        "diff --git a/old.py b/new.py\nrename from old.py\nrename to new.py\n"
        "diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
    )
    binary, renamed, deleted = parse_patch(diff)
    assert binary.binary
    assert renamed.renamed
    assert deleted.deleted


def test_crlf_in_the_diff_itself_is_accepted() -> None:
    patches = parse_patch("--- a/x.py\r\n+++ b/x.py\r\n@@ -1 +1 @@\r\n-a\r\n+b\r\n")
    assert patches[0].hunks[0].lines == [("-", "a"), ("+", "b")]


def test_a_blank_line_without_its_blank_counts_as_context() -> None:
    patches = parse_patch("--- a/x.py\n+++ b/x.py\n@@ -1,3 +1,3 @@\n a\n\n-c\n+d\n")
    assert patches[0].hunks[0].lines[1] == (" ", "")


def test_trailing_blank_lines_beyond_the_counts_are_dropped() -> None:
    diff = "--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n a\n-b\n+c\n\n\n"
    assert len(parse_patch(diff)[0].hunks[0].lines) == 3


def test_quoted_and_time_stamped_paths_are_cleaned() -> None:
    assert clean_path('"a b.py"') == "a b.py"
    assert clean_path("a.py\t2026-01-01 10:00:00") == "a.py"
    assert clean_path('"') == '"'


def test_unicode_paths_and_text() -> None:
    diff = "--- a/grüße.py\n+++ b/grüße.py\n@@ -1 +1 @@\n-x = 'ä'\n+x = '☃'\n"
    patch = parse_patch(diff)[0]
    assert patch.path == "grüße.py"
    assert apply_hunks("x = 'ä'\n", patch.hunks) == "x = '☃'\n"


# applying


def test_a_change_in_the_middle() -> None:
    assert apply("a\nb\nc\n", "@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n") == "a\nB\nc\n"


def test_the_line_number_is_only_a_hint() -> None:
    text = "x\n" * 10 + "a\nb\nc\n"
    assert apply(text, "@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n") == "x\n" * 10 + "a\nB\nc\n"


def test_two_sections_count_with_the_shift_of_the_first() -> None:
    text = "".join(f"{n}\n" for n in range(1, 21))
    diff = (
        "@@ -2,3 +2,5 @@\n 2\n+two\n+two and a half\n 3\n 4\n"
        "@@ -17,3 +19,3 @@\n 17\n-18\n+eighteen\n 19\n"
    )
    result = apply(text, diff).splitlines()
    assert "two and a half" in result
    assert "eighteen" in result
    assert "18" not in result


def test_a_text_that_is_not_there_names_the_section_and_the_difference() -> None:
    with pytest.raises(PatchError) as caught:
        apply("a\nb\nc\n", "@@ -1,3 +1,3 @@\n a\n-bx\n+B\n c\n")
    message = str(caught.value)
    assert "Section 1 of 1" in message
    assert "does not fit the file" in message
    assert "line 2 reads 'b'" in message


def test_a_similar_line_is_named_when_the_first_one_is_missing() -> None:
    with pytest.raises(PatchError, match="is similar"):
        apply("alpha beta\n", "@@ -1 +1 @@\n-alpha betx\n+z\n")


def test_a_line_that_is_nowhere_is_named() -> None:
    with pytest.raises(PatchError, match="does not occur in the file"):
        apply("a\n", "@@ -1 +1 @@\n-zzzzzz\n+y\n")


def test_blanks_at_the_line_end_are_ignored_when_nothing_else_matches() -> None:
    assert apply("a  \nb\n", "@@ -1,2 +1,2 @@\n a\n-b\n+B\n") == "a\nB\n"


def test_two_equally_near_places_are_refused() -> None:
    with pytest.raises(PatchError, match="equally near places"):
        apply("a\nb\nx\nx\nx\nx\nx\nx\na\nb\n", "@@ -5,2 +5,2 @@\n a\n-b\n+B\n")


def test_the_nearest_of_two_places_wins() -> None:
    text = "a\nb\n" + "x\n" * 10 + "a\nb\n"
    assert apply(text, "@@ -13,2 +13,2 @@\n a\n-b\n+B\n").endswith("a\nB\n")


def test_sections_out_of_order_are_refused() -> None:
    text = "a\nb\nc\nd\n"
    with pytest.raises(PatchError, match="order of the file"):
        apply(text, "@@ -3,2 +3,2 @@\n c\n-d\n+D\n@@ -1,2 +1,2 @@\n a\n-b\n+B\n")


def test_a_section_without_context_in_the_middle_is_refused() -> None:
    with pytest.raises(PatchError, match="no context lines"):
        apply("a\nb\nc\n", "@@ -2,0 +3 @@\n+new\n")


def test_lines_added_at_the_end_and_at_the_start() -> None:
    assert apply("a\nb\n", "@@ -0,0 +1 @@\n+start\n") == "start\na\nb\n"
    assert apply("a\nb\n", "@@ -2,0 +3 @@\n+end\n") == "a\nb\nend\n"


def test_a_missing_newline_at_the_end_is_kept_and_can_be_added() -> None:
    no_eol = "\\ No newline at end of file\n"
    assert apply("a\nb", f"@@ -1,2 +1,2 @@\n a\n-b\n{no_eol}+B\n{no_eol}") == "a\nB"
    assert apply("a\nb", f"@@ -1,2 +1,2 @@\n a\n-b\n{no_eol}+B\n") == "a\nB\n"


def test_crlf_files_keep_their_line_ends() -> None:
    result = apply("a\r\nb\r\nc\r\n", "@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n")
    assert result == "a\r\nB\r\nc\r\n"


def test_an_empty_file_gets_lines_and_stays_empty_when_all_are_removed() -> None:
    assert apply("", "@@ -0,0 +1,2 @@\n+a\n+b\n") == "a\nb\n"
    assert apply("a\n", "@@ -1 +0,0 @@\n-a\n") == ""


def test_a_file_without_a_final_newline_keeps_it_missing_in_the_middle() -> None:
    assert apply("a\nb\nc", "@@ -1,2 +1,2 @@\n a\n-b\n+B\n") == "a\nB\nc"


def test_removing_the_last_line_works() -> None:
    assert apply("a\nb\n", "@@ -1,2 +1 @@\n a\n-b\n") == "a\n"


# new files


def test_the_text_of_a_new_file() -> None:
    patch = parse_patch(NEW_FILE_DIFF)[0]
    assert created_text(patch) == '"""Helpers."""\n\n\nVALUE = 1\n'


def test_a_new_file_may_only_add_lines() -> None:
    patch = parse_patch("--- /dev/null\n+++ b/n.py\n@@ -0,0 +1,2 @@\n+a\n-b\n")[0]
    with pytest.raises(PatchError, match="only have lines with"):
        created_text(patch)
