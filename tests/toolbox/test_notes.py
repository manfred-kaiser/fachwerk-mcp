# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The notes of a run and the summary of what was read."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.code.toolbox.constants import NOTES_LIMIT
from tests.toolbox.support_lsp import make_box

if TYPE_CHECKING:
    from pathlib import Path

    from tests.toolbox.support_lsp import LspBox


def box_for(tmp_path: Path) -> LspBox:
    return make_box(tmp_path, {"a.py": "x = 1\n"}, None)


def test_notes_stay_and_are_capped(tmp_path: Path) -> None:
    box = box_for(tmp_path)
    for number in range(30):
        box.note(f"Finding {number}: " + "x" * 100)
    assert sum(len(note) for note in box.notes) <= NOTES_LIMIT
    assert "Finding 29" in box.notes_text()
    assert "Finding 0:" not in box.notes_text()  # the oldest go first


def test_a_note_is_one_short_line_and_the_answer_counts_the_space(
    tmp_path: Path,
) -> None:
    box = box_for(tmp_path)
    answer = box.note("one\n  two   three " + "y" * 500)
    assert box.notes[0].startswith("one two three y")
    assert len(box.notes[0]) == 400
    assert answer == f"Noted (400 of {NOTES_LIMIT} characters used)."


def test_without_notes_the_block_is_empty(tmp_path: Path) -> None:
    box = box_for(tmp_path)
    assert not box.notes_text()
    box.note("first")
    assert box.notes_text() == "Your notes from this run:\n- first"


def test_the_summary_of_the_reads(tmp_path: Path) -> None:
    box = box_for(tmp_path)
    assert box.reads_summary() == "Read: no file (index and search only)."
    box.count_read("a.py", "x" * 10)
    box.count_read("a.py", "x" * 5)
    box.count_read("b.py", "x" * 100)
    assert box.reads_summary() == "Read: 2 files, 115 characters: b.py (1x), a.py (2x)"


def test_the_summary_names_ten_files_and_says_there_are_more(tmp_path: Path) -> None:
    box = box_for(tmp_path)
    for number in range(12):
        box.count_read(f"f{number}.py", "x" * (number + 1))
    summary = box.reads_summary()
    assert summary.startswith("Read: 12 files, 78 characters: f11.py (1x)")
    assert summary.endswith(" ...")
    assert "f0.py" not in summary
