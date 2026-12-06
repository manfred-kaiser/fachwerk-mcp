# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The CSV file and the tables of a measurement."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.measure import report

if TYPE_CHECKING:
    from pathlib import Path


def row(arm: str, run: int, *, turns: int = 6, solved: bool = True) -> report.Row:
    return report.Row(
        task="callers",
        arm=arm,
        run=run,
        model="sonnet",
        status="ok",
        solved=solved,
        turns=turns,
        seconds=9.5,
        output_tokens=1200,
        first_context=9000,
        context_growth=2000,
        server_calls=1,
        native_python_edits=0,
        tool_errors=0,
    )


def test_rows_are_appended_and_read_back(tmp_path: Path) -> None:
    path = tmp_path / "runs.csv"
    assert report.read(path) == []
    rows = [row("own", 1), row("always", 1, turns=2, solved=False)]
    for item in rows:
        report.append(path, item)
    assert path.read_text(encoding="utf-8").count("task,arm,run") == 1
    assert report.read(path) == rows


def test_the_summary_has_a_table_per_task_and_a_line_per_arm() -> None:
    text = report.summary(
        [row("own", 1, turns=6), row("own", 2, turns=8), row("always", 1, turns=2)]
    )
    assert text.count("### callers") == 1
    assert "| own | 2 | 2 | 7.0 (6-8) |" in text
    assert "| always | 1 | 1 | 2.0 |" in text
    assert "2.0k" in text
