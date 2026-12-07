# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tools of `file_edits.py`: `edit_file`, `write_file`, `replace_in_files`, `apply_patch` and the tools by line number."""

from __future__ import annotations

import contextlib
import json
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.replace import MAX_HITS, PREVIEW_MARK
from fachwerk_mcp.code.toolbox import ToolError
from fachwerk_mcp.code.toolbox.constants import MAX_BATCH_FILES, MAX_REPLACE_FILES
from tests.toolbox.support_file_edits import make_box, snapshot

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.toolbox.support_file_edits import EditBox

LINES = (
    '"""Sample."""\n'
    "\n"
    "LIMIT = 3\n"
    "\n"
    "\n"
    "def first() -> int:\n"
    '    """One."""\n'
    "    return LIMIT\n"
    "\n"
    "\n"
    "def second() -> int:\n"
    '    """Two."""\n'
    "    return 2\n"
)


@pytest.fixture
def box(tmp_path: Path) -> EditBox:
    return make_box(tmp_path / "proj", extra={"lines_sample.py": LINES})


def text(box: EditBox, rel: str) -> str:
    return (box.root / rel).read_text(encoding="utf-8")


def refused(box: EditBox, call: Callable[[], object]) -> str:
    """Run a tool that must refuse; the files must be as before. Return the message."""
    before = snapshot(box.root)
    changes = len(box.changes)
    with pytest.raises(ToolError) as caught:
        call()
    assert snapshot(box.root) == before, "nothing was written"
    assert len(box.changes) == changes
    return str(caught.value)


# -- edit_file
def test_edit_file_replaces_a_text_once_and_reports_the_write(box: EditBox) -> None:
    answer = box.edit_file(
        "pkg/models.py", "self.published = True", "self.published = False"
    )
    assert answer.startswith("pkg/models.py written.")
    assert "self.published = False" in text(box, "pkg/models.py")
    assert [c.rel for c in box.changes] == ["pkg/models.py"]
    assert box.version == 1


def test_edit_file_changes_a_pyi_file_too(box: EditBox) -> None:
    box.edit_file("stub.pyi", "b", "B")
    assert text(box, "stub.pyi") == "a\nB\nc\n"


def test_edit_file_says_when_the_text_is_missing_or_ambiguous(box: EditBox) -> None:
    before = snapshot(box.root)
    missing = box.edit_file("pkg/models.py", "text that is not there", "x")
    assert "does not occur in pkg/models.py" in missing
    assert "Nothing was written." in missing
    twice = box.edit_file("pkg/services.py", "title", "name")
    assert "occurs" in twice
    assert "times in pkg/services.py" in twice
    assert snapshot(box.root) == before


def test_edit_file_names_a_similar_line_for_a_near_miss(box: EditBox) -> None:
    answer = box.edit_file("pkg/models.py", "def publish(self) -> int:", "x")
    assert "Similar lines:" in answer


def test_edit_file_accepts_a_text_that_differs_only_in_layout(box: EditBox) -> None:
    answer = box.edit_file(
        "pkg/services.py",
        "def slugify_title(title:str)->str:",
        "def slugify_title(title: str, sep: str = '-') -> str:",
    )
    assert "matched only after adjusting the formatting" in answer
    assert "sep: str" in text(box, "pkg/services.py")


def test_edit_file_in_regex_mode(box: EditBox) -> None:
    box.edit_file(
        "pkg/models.py", r"width: int = (\d+)", r"width: int = \1 + 1", "regex"
    )
    assert "width: int = 40 + 1" in text(box, "pkg/models.py")
    many = box.edit_file(
        "pkg/services.py",
        r"\btitle\b",
        "name",
        "regex",
    )
    assert "times in pkg/services.py" in many
    assert "allow_multiple" in many
    answer = box.edit_file(
        "pkg/services.py", r"\btitle\b", "name", "regex", allow_multiple=True
    )
    assert "places replaced" in answer
    assert "name.lower()" in text(box, "pkg/services.py")


def test_edit_file_rejects_an_unknown_mode_and_a_bad_pattern(box: EditBox) -> None:
    assert 'mode must be "literal" or "regex"' in box.edit_file(
        "stub.pyi", "a", "b", "glob"
    )
    assert "Invalid regular expression" in box.edit_file("stub.pyi", "(", "b", "regex")
    assert text(box, "stub.pyi") == "a\nb\nc\n"


def test_edit_file_that_breaks_the_syntax_is_refused_by_the_gate(box: EditBox) -> None:
    message = refused(
        box,
        lambda: box.edit_file(
            "pkg/services.py",
            "def slugify_title(title: str) -> str:",
            "def slugify_title(title: str) -> str",
        ),
    )
    assert "not be valid Python" in message


def test_edit_file_outside_the_project_and_in_git_is_refused(box: EditBox) -> None:
    assert "outside the project" in refused(
        box, lambda: box.edit_file("../x.txt", "a", "b")
    )
    assert "reserved" in refused(box, lambda: box.edit_file(".git/config", "a", "b"))


NOT_PYTHON = ("notes.txt", "docs/guide.md", "config.toml", "run.sh")


def _add_not_python(box: EditBox) -> None:
    """Add a configuration file and a shell script next to the text files of the sample project."""
    (box.root / "config.toml").write_text('[tool]\nname = "old"\n', encoding="utf-8")
    (box.root / "run.sh").write_text("#!/bin/sh\necho old\n", encoding="utf-8")


@pytest.mark.parametrize("rel", NOT_PYTHON)
def test_edit_file_changes_only_python_files(box: EditBox, rel: str) -> None:
    _add_not_python(box)
    message = refused(box, lambda: box.edit_file(rel, "old", "new"))
    assert message.startswith("edit_file changes only Python files (.py, .pyi)")
    assert f"{rel} is not one" in message
    assert "tools of your client" in message
    assert "Nothing was written." in message


@pytest.mark.parametrize("rel", [*NOT_PYTHON, "new.sh", "README.md"])
def test_write_file_creates_and_overwrites_only_python_files(
    box: EditBox, rel: str
) -> None:
    _add_not_python(box)
    message = refused(box, lambda: box.write_file(rel, "x\n"))
    assert message.startswith("write_file changes only Python files (.py, .pyi)")


@pytest.mark.parametrize("rel", NOT_PYTHON)
def test_the_line_tools_change_only_python_files(box: EditBox, rel: str) -> None:
    _add_not_python(box)
    box.files.mark_seen(rel)
    for call in (
        lambda: box.replace_lines(rel, 1, 1, "x"),
        lambda: box.delete_lines(rel, 1, 1),
        lambda: box.insert_at_line(rel, 1, "x"),
    ):
        assert "changes only Python files" in refused(box, call)


@pytest.mark.parametrize("rel", NOT_PYTHON)
def test_apply_patch_with_a_file_that_is_not_python_writes_no_file(
    box: EditBox, rel: str
) -> None:
    _add_not_python(box)
    other = f"--- a/{rel}\n+++ b/{rel}\n@@ -1 +1 @@\n-{text(box, rel).splitlines()[0]}\n+changed\n"
    message = refused(box, lambda: box.apply_patch(PATCH + other))
    assert message.startswith(f"File {rel}: apply_patch changes only Python files")
    assert "width: int = 40" in text(box, "pkg/models.py")
    created = "--- /dev/null\n+++ b/new.sh\n@@ -0,0 +1 @@\n+echo hi\n"
    assert "File new.sh: apply_patch changes only Python files" in refused(
        box, lambda: box.apply_patch(PATCH + created)
    )


def test_replace_in_files_with_a_hit_in_a_file_that_is_not_python_changes_nothing(
    box: EditBox,
) -> None:
    _add_not_python(box)
    messages = [
        refused(box, lambda: box.replace_in_files("old", "new", glob="*")),
        refused(
            box, lambda: box.replace_in_files("old", "new", glob="*", dry_run=True)
        ),
    ]
    for message in messages:
        assert message.startswith("replace_in_files changes only Python files")
        assert "docs/guide.md" in message
        assert "config.toml" in message
        assert "no file was changed" in message
    # a glob that meets only Python files still works
    assert "hits replaced" in box.replace_in_files("title", "name", glob="*.py")


def test_the_secret_check_comes_before_the_check_for_python(box: EditBox) -> None:
    for call in (
        lambda: box.edit_file(".env", "abc", "xyz"),
        lambda: box.write_file("key.pem", "x\n"),
        lambda: box.apply_patch(
            "--- a/.env\n+++ b/.env\n@@ -1 +1 @@\n-KEY=abc\n+KEY=xyz\n"
        ),
    ):
        assert "credentials file" in refused(box, call)
    assert "outside the project" in refused(
        box, lambda: box.write_file("../escape.sh", "x\n")
    )
    assert "reserved" in refused(box, lambda: box.write_file(".git/hooks/x.sh", "x\n"))


@pytest.mark.parametrize("name", [".env", "key.pem", "deploy/id_rsa", "x.vault"])
def test_secret_files_are_not_changed(box: EditBox, name: str) -> None:
    box.files.protected = (
        *box.files.protected,
        "*.vault",
    )  # the patterns are a parameter
    (box.root / name).parent.mkdir(exist_ok=True)
    (box.root / name).write_text("KEY=abc\n", encoding="utf-8")
    message = refused(box, lambda: box.edit_file(name, "abc", "xyz"))
    assert "credentials file" in message
    assert "is not changed" in message
    assert text(box, name) == "KEY=abc\n"


# -- write_file
def test_write_file_creates_a_new_file_with_its_folders(box: EditBox) -> None:
    answer = box.write_file("pkg/sub/extra.py", "VALUE = 1\n")
    assert answer.startswith("pkg/sub/extra.py written.")
    assert text(box, "pkg/sub/extra.py") == "VALUE = 1\n"
    assert box.changes[0].before is None


def test_write_file_refuses_secrets_and_broken_code(box: EditBox) -> None:
    assert "is not written" in refused(
        box, lambda: box.write_file("new.pem", "KEY=1\n")
    )
    assert "not be valid Python" in refused(
        box, lambda: box.write_file("new.py", "def f(:\n")
    )
    assert not (box.root / "new.py").exists()


def test_write_file_does_not_overwrite_python_code(box: EditBox) -> None:
    message = refused(box, lambda: box.write_file("pkg/models.py", "x = 1\n"))
    assert "exists already" in message
    assert "replace_symbol" in message


def test_write_file_overwrites_a_text_file_only_after_reading_it(box: EditBox) -> None:
    assert "you have not read it" in refused(
        box, lambda: box.write_file("stub.pyi", "x\n")
    )
    box.files.mark_seen("stub.pyi")
    box.files.read("stub.pyi")
    box.write_file("stub.pyi", "x\n")
    assert text(box, "stub.pyi") == "x\n"


def test_write_file_refuses_a_file_that_changed_since_it_was_read(box: EditBox) -> None:
    box.files.read("stub.pyi")
    box.files.mark_seen("stub.pyi")
    (box.root / "stub.pyi").write_text("changed outside\n", encoding="utf-8")
    message = refused(box, lambda: box.write_file("stub.pyi", "x\n"))
    assert "has changed since you read it" in message
    assert text(box, "stub.pyi") == "changed outside\n"


def test_a_file_only_touched_after_reading_is_not_stale(box: EditBox) -> None:
    box.files.read("stub.pyi")
    box.files.mark_seen("stub.pyi")
    (box.root / "stub.pyi").write_text("a\nb\nc\n", encoding="utf-8")  # same content
    box.write_file("stub.pyi", "x\n")
    assert text(box, "stub.pyi") == "x\n"


# -- replace_in_files
def test_replace_in_files_replaces_everywhere_and_checks_every_file(
    box: EditBox,
) -> None:
    answer = box.replace_in_files("title", "name")
    assert "hits replaced in 2 files" in answer
    assert "pkg/models.py written." in answer
    assert "name[:width]" in text(box, "pkg/models.py")
    assert sorted(c.rel for c in box.changes) == ["pkg/models.py", "pkg/services.py"]
    assert len(box.history) == 1, "a batch is one group of undo entries"


def test_replace_in_files_dry_run_shows_numbered_hits_and_writes_nothing(
    box: EditBox,
) -> None:
    before = snapshot(box.root)
    answer = box.replace_in_files("title", "name", dry_run=True)
    assert answer.startswith(PREVIEW_MARK)
    assert "7 hits in 2 files" in answer
    assert snapshot(box.root) == before
    assert box.changes == []


def test_replace_in_files_takes_only_the_chosen_hits(box: EditBox) -> None:
    preview = box.replace_in_files("title", "name", dry_run=True, hits="1")
    assert "(not selected)" in preview
    box.replace_in_files("title", "name", hits="1")
    now = text(box, "pkg/models.py") + text(box, "pkg/services.py")
    assert now.count("name") == 1


def test_replace_in_files_reports_no_hits_and_a_wrong_count(box: EditBox) -> None:
    answer = box.replace_in_files("does_not_occur", "x")
    assert answer.startswith("No hits (")
    message = refused(
        box, lambda: box.replace_in_files("title", "name", expected_count=1)
    )
    assert "were expected" in message
    assert "dry_run=true" in message
    assert "Hit 9 does not exist" in refused(
        box, lambda: box.replace_in_files("title", "name", hits="9")
    )


def test_replace_in_files_follows_the_glob_and_leaves_secrets_alone(
    box: EditBox,
) -> None:
    box.replace_in_files("title", "name", glob="services.py, *.pyi")
    box.replace_in_files(
        "KEY", "LOCK", glob="*.pem"
    )  # no hits: the secret files are not even searched
    assert text(box, "key.pem") == "KEY=abc\n"
    box.replace_in_files("KEY", "LOCK", glob=".env,*.pem")
    assert text(box, ".env") == "KEY=abc\n"
    assert not any(c.rel.endswith(".env") for c in box.changes)


def test_replace_in_files_in_regex_mode(box: EditBox) -> None:
    box.replace_in_files(r"def (\w+)_title", r"def \1_heading", mode="regex")
    assert "def slugify_heading" in text(box, "pkg/services.py")
    assert "Invalid regular expression" in refused(
        box, lambda: box.replace_in_files("(", "x", mode="regex")
    )
    assert "empty place" in refused(
        box, lambda: box.replace_in_files("x*", "y", mode="regex")
    )


def test_replace_in_files_is_all_or_nothing_when_the_gate_blocks_one_file(
    box: EditBox,
) -> None:
    message = refused(
        box, lambda: box.replace_in_files("self.title[:width]", "self.title is 1")
    )
    assert "Nothing was written (all or nothing), the check refuses:" in message
    assert "- pkg/models.py:" in message
    assert "self.title is 1" in message


def test_replace_in_files_is_all_or_nothing_when_one_file_breaks_the_syntax(
    box: EditBox,
) -> None:
    message = refused(box, lambda: box.replace_in_files("title", "title("))
    assert "Nothing was written (all or nothing)" in message
    assert not (box.root / "pkg/models.py").read_text(encoding="utf-8").count("title(")


def test_replace_in_files_limits_hits_and_files(tmp_path: Path) -> None:
    box = make_box(tmp_path / "proj", extra={"wide.py": "a" * (MAX_HITS + 1)})
    assert "pattern is too broad" in refused(
        box, lambda: box.replace_in_files("a", "b", glob="wide.py")
    )
    many = {f"gen/m{n}.py": f"V{n} = {n}\n" for n in range(MAX_REPLACE_FILES + 1)}
    box = make_box(tmp_path / "many", extra=many)
    message = refused(box, lambda: box.replace_in_files("V", "W", glob="m*.py"))
    assert f"at most {MAX_REPLACE_FILES} per call" in message


def test_replace_in_files_skips_a_file_that_is_no_text(box: EditBox) -> None:
    (box.root / "blob.py").write_bytes(b"\xff\xfe title")
    box.replace_in_files("title", "name", glob="*.py")
    assert "name[:width]" in text(box, "pkg/models.py")


# -- the tools by line number
def test_line_tools_need_a_read_first(box: EditBox) -> None:
    assert "has not been read yet" in refused(
        box, lambda: box.delete_lines("stub.pyi", 1, 1)
    )
    assert "has not been read yet" in refused(
        box, lambda: box.replace_lines("stub.pyi", 1, 1, "x")
    )
    assert "has not been read yet" in refused(
        box, lambda: box.insert_at_line("stub.pyi", 1, "x")
    )
    assert text(box, "stub.pyi") == "a\nb\nc\n"


def test_line_tools_refuse_a_file_changed_since_the_read(box: EditBox) -> None:
    box.files.mark_seen("stub.pyi")
    (box.root / "stub.pyi").write_text("x\ny\nz\nw\n", encoding="utf-8")
    message = refused(box, lambda: box.delete_lines("stub.pyi", 1, 1))
    assert "has changed since you read it" in message


def test_line_tools_refuse_secret_files(box: EditBox) -> None:
    box.files.mark_seen(".env")
    assert "credentials file" in refused(box, lambda: box.delete_lines(".env", 1, 1))


def test_after_a_line_write_the_file_must_be_read_again(box: EditBox) -> None:
    box.files.mark_seen("stub.pyi")
    answer = box.delete_lines("stub.pyi", 1, 1)
    assert "code_read before the next line change" in answer
    assert text(box, "stub.pyi") == "b\nc\n"
    assert "has not been read yet" in refused(
        box, lambda: box.delete_lines("stub.pyi", 1, 1)
    )


def test_replace_and_insert_lines(box: EditBox) -> None:
    box.files.mark_seen("stub.pyi")
    box.replace_lines("stub.pyi", 2, 3, "bc\n")
    assert text(box, "stub.pyi") == "a\nbc\n"
    box.files.mark_seen("stub.pyi")
    box.insert_at_line("stub.pyi", 2, "new")
    assert text(box, "stub.pyi") == "a\nnew\nbc\n"
    box.files.mark_seen("stub.pyi")
    box.insert_at_line("stub.pyi", 4, "end")
    assert text(box, "stub.pyi") == "a\nnew\nbc\nend\n"


def test_lines_that_do_not_exist_are_refused(box: EditBox) -> None:
    box.files.mark_seen("stub.pyi")
    answers = (
        box.replace_lines("stub.pyi", 2, 9, "x"),
        box.replace_lines("stub.pyi", 0, 1, "x"),
        box.insert_at_line("stub.pyi", 9, "x"),
    )
    for answer in answers:
        assert "do not exist" in answer
    assert text(box, "stub.pyi") == "a\nb\nc\n"


def test_a_python_line_edit_goes_through_the_gate(box: EditBox) -> None:
    box.files.mark_seen("lines_sample.py")
    box.replace_lines("lines_sample.py", 13, 13, "    return 20\n")
    assert "return 20" in text(box, "lines_sample.py")
    box.files.mark_seen("lines_sample.py")
    before = text(box, "lines_sample.py")
    message = refused(
        box, lambda: box.replace_lines("lines_sample.py", 13, 13, "    return (\n")
    )
    assert "not be valid Python" in message
    assert text(box, "lines_sample.py") == before


def test_a_python_line_edit_must_stay_in_its_definition(box: EditBox) -> None:
    box.files.mark_seen("lines_sample.py")
    message = refused(
        box,
        lambda: box.replace_lines(
            "lines_sample.py",
            8,
            8,
            '    return 1\n\n\ndef third() -> int:\n    """Three."""\n    return 3',
        ),
    )
    assert "outside of what was meant" in message


def test_the_line_tools_are_in_the_tool_table_only_when_asked_for(box: EditBox) -> None:
    box.line_tools = False
    assert "replace_lines" not in box.tool_names(write=True)
    box.line_tools = True
    assert "replace_lines" in box.tool_names(write=True)
    assert "replace_lines" not in box.tool_names(write=False)


# -- apply_patch
PATCH = (
    "--- a/pkg/models.py\n"
    "+++ b/pkg/models.py\n"
    "@@ -4,3 +4,3 @@ class Article:\n"
    "-    def headline(self, width: int = 40) -> str:\n"
    "+    def headline(self, width: int = 30) -> str:\n"
    '         """Return the title."""\n'
    "         return self.title[:width]\n"
)


def test_apply_patch_changes_a_file(box: EditBox) -> None:
    answer = box.apply_patch(PATCH)
    assert "Diff applied: 1 files" in answer
    assert "width: int = 30" in text(box, "pkg/models.py")


def test_apply_patch_changes_several_files_and_creates_one(box: EditBox) -> None:
    patch = (
        PATCH
        + "--- a/stub.pyi\n+++ b/stub.pyi\n@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n"
        + "--- /dev/null\n+++ b/pkg/fresh.py\n@@ -0,0 +1,2 @@\n+VALUE = 1\n+OTHER = 2\n"
    )
    answer = box.apply_patch(patch)
    assert "Diff applied: 3 files" in answer
    assert text(box, "stub.pyi") == "a\nB\nc\n"
    assert text(box, "pkg/fresh.py") == "VALUE = 1\nOTHER = 2\n"
    assert len(box.history) == 1


def test_apply_patch_names_the_file_when_a_section_does_not_fit(box: EditBox) -> None:
    patch = PATCH.replace("width: int = 40", "width: int = 99")
    message = refused(box, lambda: box.apply_patch(patch))
    assert message.startswith("File pkg/models.py:")
    assert "Section 1 of 1" in message
    assert "all files are unchanged" in message


def test_apply_patch_with_one_bad_file_writes_none(box: EditBox) -> None:
    patch = PATCH + "--- a/stub.pyi\n+++ b/stub.pyi\n@@ -1,3 +1,3 @@\n x\n-y\n+z\n w\n"
    message = refused(box, lambda: box.apply_patch(patch))
    assert message.startswith("File stub.pyi:")


def test_apply_patch_refuses_what_a_diff_cannot_do(box: EditBox) -> None:
    deleted = "--- a/stub.pyi\n+++ /dev/null\n@@ -1,3 +0,0 @@\n-a\n-b\n-c\n"
    assert "delete_file" in refused(box, lambda: box.apply_patch(deleted))
    renamed = "diff --git a/stub.pyi b/other.txt\nsimilarity index 100%\nrename from stub.pyi\nrename to other.txt\n"
    assert "move_file" in refused(box, lambda: box.apply_patch(renamed))
    twice = PATCH + PATCH
    assert "several times" in refused(box, lambda: box.apply_patch(twice))
    exists = "--- /dev/null\n+++ b/stub.pyi\n@@ -0,0 +1 @@\n+x\n"
    assert "exists already" in refused(box, lambda: box.apply_patch(exists))
    missing = "--- a/nope.py\n+++ b/nope.py\n@@ -1 +1 @@\n-x\n+y\n"
    assert "does not exist" in refused(box, lambda: box.apply_patch(missing))
    assert "cannot be read" in refused(
        box, lambda: box.apply_patch("this is not a diff")
    )


def test_apply_patch_refuses_secret_files(box: EditBox) -> None:
    patch = "--- a/.env\n+++ b/.env\n@@ -1 +1 @@\n-KEY=abc\n+KEY=xyz\n"
    assert "credentials file" in refused(box, lambda: box.apply_patch(patch))
    assert text(box, ".env") == "KEY=abc\n"


def test_apply_patch_refuses_a_result_that_is_no_python(box: EditBox) -> None:
    patch = PATCH.replace(
        "+    def headline(self, width: int = 30) -> str:",
        "+    def headline(self, width: int = 30) -> str",
    )
    assert "not be valid Python" in refused(box, lambda: box.apply_patch(patch))


def test_apply_patch_is_all_or_nothing_in_the_gate(box: EditBox) -> None:
    patch = (
        PATCH
        + '--- a/pkg/services.py\n+++ b/pkg/services.py\n@@ -6,1 +6,1 @@\n-    return "-".join(title.lower().split())\n+    return title is 1\n'
    )
    message = refused(box, lambda: box.apply_patch(patch))
    assert "Nothing was written (all or nothing)" in message
    assert "- pkg/services.py:" in message
    assert "width: int = 40" in text(box, "pkg/models.py")


def test_apply_patch_takes_at_most_the_batch_limit_of_files(box: EditBox) -> None:
    patch = "".join(
        f"--- /dev/null\n+++ b/gen/m{n}.py\n@@ -0,0 +1 @@\n+V{n} = {n}\n"
        for n in range(MAX_BATCH_FILES + 1)
    )
    assert f"at most {MAX_BATCH_FILES} per call" in refused(
        box, lambda: box.apply_patch(patch)
    )


# -- corners
def test_a_regex_edit_over_two_definitions_is_anchored_to_both(box: EditBox) -> None:
    answer = box.edit_file(
        "pkg/services.py",
        r'"""Return (?:a|the) (\w+)\."""',
        r'"""Return the \1 (checked)."""',
        "regex",
        allow_multiple=True,
    )
    assert "2 places replaced" in answer
    assert text(box, "pkg/services.py").count("(checked)") == 2


def test_a_regex_edit_outside_of_any_definition_is_anchored_to_the_module(
    box: EditBox,
) -> None:
    box.edit_file(
        "pkg/services.py",
        r"^from pkg\.models import Article$",
        "import pkg.models\nfrom pkg.models import Article",
        "regex",
    )
    assert text(box, "pkg/services.py").startswith("import pkg.models\nfrom pkg.models")


def test_a_text_that_matches_in_two_places_after_adjusting_is_ambiguous(
    box: EditBox,
) -> None:
    (box.root / "twice.pyi").write_text("f(a, b)\nf(a,b)\n", encoding="utf-8")
    answer = box.edit_file("twice.pyi", "f( a,b )", "g()")
    assert "matches 2 places in twice.pyi once the formatting is adjusted" in answer
    assert text(box, "twice.pyi") == "f(a, b)\nf(a,b)\n"


def test_a_python_file_that_does_not_parse_can_be_repaired_by_a_text_edit(
    box: EditBox,
) -> None:
    (box.root / "broken.py").write_text("def f(:\n    return 1\n", encoding="utf-8")
    box.edit_file("broken.py", "def f(:", "def f():")
    assert text(box, "broken.py") == "def f():\n    return 1\n"


def test_the_preview_shows_a_limited_number_of_hits(tmp_path: Path) -> None:
    many = make_box(tmp_path / "proj", extra={"many.py": "x\n" * 60})
    answer = many.replace_in_files("x", "y", glob="many.py", dry_run=True)
    assert "60 hits in 1 files" in answer
    assert "(and 20 more hits)" in answer
    assert text(many, "many.py") == "x\n" * 60


def test_apply_patch_does_not_take_binary_files(box: EditBox) -> None:
    patch = (
        "diff --git a/img.png b/img.png\nBinary files a/img.png and b/img.png differ\n"
    )
    assert "binary" in refused(box, lambda: box.apply_patch(patch)).lower()


def _note_tree(box: EditBox) -> None:
    """Add notes below `notes/`, a deeper one and one outside the folder; each holds the word `needle`."""
    for rel in ("notes/a.py", "notes/deep/b.py", "top.py", "other/a.py"):
        path = box.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("needle\n", encoding="utf-8")


def _found(box: EditBox, glob: str) -> list[str]:
    """Return the notes a dry run with this glob would change."""
    answer = box.replace_in_files("needle", "pin", glob=glob, dry_run=True)
    return [
        rel
        for rel in ("notes/a.py", "notes/deep/b.py", "top.py", "other/a.py")
        if rel in answer
    ]


def test_a_glob_with_a_folder_matches_the_path(box: EditBox) -> None:
    _note_tree(box)
    assert _found(box, "notes/*.py") == ["notes/a.py"]
    assert _found(box, "notes/a.py") == ["notes/a.py"]


def test_a_glob_with_double_star_matches_any_number_of_folders(box: EditBox) -> None:
    _note_tree(box)
    assert _found(box, "**/*.py") == [
        "notes/a.py",
        "notes/deep/b.py",
        "top.py",
        "other/a.py",
    ]
    assert _found(box, "notes/**/*.py") == ["notes/a.py", "notes/deep/b.py"]


def test_a_glob_without_a_slash_matches_the_file_name_at_every_level(
    box: EditBox,
) -> None:
    _note_tree(box)
    assert _found(box, "a.py") == ["notes/a.py", "other/a.py"]
    assert _found(box, "*.py") == [
        "notes/a.py",
        "notes/deep/b.py",
        "top.py",
        "other/a.py",
    ]


# -- edit_file: a new definition in front of or behind an existing one
def test_edit_file_inserts_a_new_definition_before_an_existing_one(
    box: EditBox,
) -> None:
    box.edit_file(
        "lines_sample.py",
        "def second() -> int:",
        "class New:\n    value = 1\n\n\ndef second() -> int:",
    )
    written = text(box, "lines_sample.py")
    assert "return LIMIT\n\n\nclass New:\n    value = 1\n\n\ndef second()" in written


def test_edit_file_inserts_a_new_definition_behind_an_existing_one(
    box: EditBox,
) -> None:
    box.edit_file(
        "lines_sample.py",
        '    """One."""\n    return LIMIT\n',
        '    """One."""\n    return LIMIT\n\n\ndef extra() -> int:\n    return 5\n',
    )
    assert "def extra() -> int:" in text(box, "lines_sample.py")


def test_edit_file_inserts_a_method_before_a_method(tmp_path: Path) -> None:
    box = make_box(
        tmp_path / "proj",
        extra={"k.py": "class K:\n    def a(self) -> int:\n        return 1\n"},
    )
    box.edit_file(
        "k.py",
        "    def a(self) -> int:",
        "    def b(self) -> int:\n        return 2\n\n    def a(self) -> int:",
    )
    assert "def b(self)" in text(box, "k.py")


def test_edit_file_still_refuses_an_edit_that_changes_another_definition(
    box: EditBox,
) -> None:
    message = refused(
        box,
        lambda: box.edit_file(
            "lines_sample.py",
            "def second() -> int:",
            "def second() -> int:\n    return 7\n\n\ndef first() -> str:",
        ),
    )
    assert message


ENTRY = (
    "from dataclasses import dataclass\n"
    "\n"
    "\n"
    "@dataclass\n"
    "class Entry:\n"
    "    key: str\n"
    "    was_generated: bool\n"
    "\n"
    "\n"
    "def make() -> Entry:\n"
    "    return Entry(key='a', was_generated=True)\n"
)


@pytest.mark.parametrize("batch", [False, True], ids=["edit_file", "apply_changes"])
def test_a_line_added_at_the_end_of_a_class_is_accepted(
    tmp_path: Path, *, batch: bool
) -> None:
    """The text ends with a line break, and the last line of the class is the last line it names: the edit still belongs to that class."""
    box = make_box(tmp_path / "proj", extra={"entry.py": ENTRY})
    old, new = (
        "    was_generated: bool\n",
        "    was_generated: bool\n    fingerprint: str\n",
    )
    if batch:
        change = {
            "tool": "edit_file",
            "path": "entry.py",
            "old_string": old,
            "new_string": new,
        }
        box.apply_changes(json.dumps([change]))
    else:
        box.edit_file("entry.py", old, new)
    assert "    fingerprint: str\n" in text(box, "entry.py")


TWIN_CLASSES = (
    "class First:\n"
    "    limit = 3\n"
    "\n"
    "    def run(self) -> int:\n"
    "        total = self.limit\n"
    "        return total\n"
    "\n"
    "\n"
    "class Second:\n"
    "    limit = 3\n"
    "\n"
    "    def run(self) -> int:\n"
    "        total = self.limit\n"
    "        return total + 1\n"
    "\n"
    "\n"
    "def run() -> int:\n"
    "    total = 3\n"
    "    return total\n"
)


def candidate_texts(source: str) -> list[str]:
    """Return every line, and every two lines in a row, with and without the final line break."""
    lines = source.splitlines(keepends=True)
    found = [line for line in lines if line.strip()]
    found += ["".join(lines[n : n + 2]) for n in range(len(lines) - 1)]
    return sorted(
        {text.rstrip("\n") for text in found if text.strip()}
        | {text for text in found if text.strip()}
    )


def test_an_edit_lands_on_the_text_it_names_or_changes_nothing(tmp_path: Path) -> None:
    """Ground truth: for every text of a file with repeated lines, the result is the file with exactly that one place replaced, or the file as it was. Never another place."""
    box = make_box(tmp_path / "proj", extra={"twins.py": TWIN_CLASSES})
    wrong: list[str] = []
    applied = 0
    for number, old in enumerate(candidate_texts(TWIN_CLASSES)):
        (box.root / "twins.py").write_text(TWIN_CLASSES, encoding="utf-8")
        box.files.seen.pop("twins.py", None)
        new = f"# marker {number}\n{old}"
        with contextlib.suppress(ToolError):
            box.edit_file("twins.py", old, new)
        after = text(box, "twins.py")
        applied += after != TWIN_CLASSES
        expected = TWIN_CLASSES.replace(old, new, 1)
        if after not in {TWIN_CLASSES, expected} or (
            TWIN_CLASSES.count(old) > 1 and after != TWIN_CLASSES
        ):
            wrong.append(old)
    assert not wrong
    assert applied >= 5, "the test must also see edits that are written"


def test_edit_file_with_allow_multiple_replaces_every_occurrence(
    tmp_path: Path,
) -> None:
    box = make_box(tmp_path / "proj", extra={"twins.py": TWIN_CLASSES})
    answer = box.edit_file("twins.py", "limit = 3", "limit = 4", allow_multiple=True)
    assert "2 places replaced (line 2, 10)" in answer
    assert text(box, "twins.py") == TWIN_CLASSES.replace("limit = 3", "limit = 4")


def test_edit_file_without_allow_multiple_names_the_way_out(tmp_path: Path) -> None:
    box = make_box(tmp_path / "proj", extra={"twins.py": TWIN_CLASSES})
    message = box.edit_file("twins.py", "total = self.limit", "total = 0")
    assert "occurs 2 times" in message
    assert "allow_multiple=true to replace all 2" in message
    assert text(box, "twins.py") == TWIN_CLASSES


def test_apply_changes_takes_allow_multiple_for_a_literal_text(tmp_path: Path) -> None:
    box = make_box(tmp_path / "proj", extra={"twins.py": TWIN_CLASSES})
    change = {
        "tool": "edit_file",
        "path": "twins.py",
        "old_string": "limit = 3",
        "new_string": "limit = 4",
        "allow_multiple": True,
    }
    box.apply_changes(json.dumps([change]))
    assert text(box, "twins.py").count("limit = 4") == 2


# -- edit_file: code of the class or module next to the definition the text names
FIELD_CLASS = (
    "class K:\n"
    "    count: int = 0\n"
    "\n"
    "    def a(self) -> int:\n"
    "        return 1\n"
    "\n"
    "    def b(self) -> int:\n"
    "        return 2\n"
)


def _edit(box: EditBox, rel: str, old: str, new: str, *, batch: bool) -> None:
    """Make one `edit_file` change, alone or as a batch of one."""
    if batch:
        change = {
            "tool": "edit_file",
            "path": rel,
            "old_string": old,
            "new_string": new,
        }
        box.apply_changes(json.dumps([change]))
    else:
        box.edit_file(rel, old, new)


@pytest.mark.parametrize("batch", [False, True], ids=["edit_file", "apply_changes"])
def test_a_field_put_in_front_of_a_method_is_accepted(
    tmp_path: Path, *, batch: bool
) -> None:
    """The text names the header of the method, the new line is a statement of the class: the edit belongs to the class, the method stays as it was."""
    box = make_box(tmp_path / "proj", extra={"k.py": FIELD_CLASS})
    _edit(
        box,
        "k.py",
        "    def b(self) -> int:",
        "    extra: int = 0\n\n    def b(self) -> int:",
        batch=batch,
    )
    assert "    extra: int = 0\n\n    def b(self) -> int:" in text(box, "k.py")


@pytest.mark.parametrize("batch", [False, True], ids=["edit_file", "apply_changes"])
def test_a_field_and_a_changed_method_in_one_edit_are_still_refused(
    tmp_path: Path, *, batch: bool
) -> None:
    box = make_box(tmp_path / "proj", extra={"k.py": FIELD_CLASS})
    message = refused(
        box,
        lambda: _edit(
            box,
            "k.py",
            "    def b(self) -> int:",
            "    extra: int = 0\n\n    def b(self, n: int) -> int:",
            batch=batch,
        ),
    )
    assert "outside of what was meant" in message
    assert "changed K" in message
    assert "The edit covers the definition K.b." in message


@pytest.mark.parametrize("batch", [False, True], ids=["edit_file", "apply_changes"])
def test_a_text_that_reaches_from_a_class_into_the_module_code_may_change_both(
    tmp_path: Path, *, batch: bool
) -> None:
    """The text names the last line of the class and the line after it: a field at the end of the class and the module code belong to what the text names."""
    source = "class Row:\n    task: str\n    arm: str\n\n\nCOLUMNS = ('task', 'arm')\n"
    box = make_box(tmp_path / "proj", extra={"row.py": source})
    _edit(
        box,
        "row.py",
        "    arm: str\n\n\nCOLUMNS = ('task', 'arm')\n",
        "    arm: str\n    run: int = 0\n\n\nCOLUMNS = ('task', 'arm', 'run')\n",
        batch=batch,
    )
    written = text(box, "row.py")
    assert "    run: int = 0\n" in written
    assert "'run')" in written


@pytest.mark.parametrize("batch", [False, True], ids=["edit_file", "apply_changes"])
def test_a_text_that_reaches_from_one_class_into_the_head_of_the_next_may_change_both(
    tmp_path: Path, *, batch: bool
) -> None:
    """The text names the end of the first class and the head of the second one: a docstring for the second class and one for its method belong to what the text names."""
    source = (
        "class Tool:\n    name: str\n\n\n"
        "class Server:\n    def tools(self) -> list[str]:\n        return []\n"
    )
    box = make_box(tmp_path / "proj", extra={"s.py": source})
    _edit(
        box,
        "s.py",
        "    name: str\n\n\nclass Server:\n    def tools(self) -> list[str]:\n",
        "    name: str\n\n\nclass Server:\n    '''The server.'''\n\n    def tools(self) -> list[str]:\n        '''Its tools.'''\n",
        batch=batch,
    )
    written = text(box, "s.py")
    assert "'''The server.'''" in written
    assert "'''Its tools.'''" in written


def test_a_text_that_reaches_into_the_module_code_may_not_change_another_class(
    tmp_path: Path,
) -> None:
    """A decorator at the end of the new text lands on the class behind it, which the text does not name: that class changed by accident."""
    source = (
        "class Row:\n    task: str\n\n\nCOLUMNS = ('task',)\n\n\n"
        "class Other:\n    name: str\n"
    )
    box = make_box(tmp_path / "proj", extra={"row.py": source})
    message = refused(
        box,
        lambda: box.edit_file(
            "row.py",
            "    task: str\n\n\nCOLUMNS = ('task',)\n",
            "    task: str\n\n\nCOLUMNS = ('task',)\n\n\n@register\n",
        ),
    )
    assert "changed Other" in message
