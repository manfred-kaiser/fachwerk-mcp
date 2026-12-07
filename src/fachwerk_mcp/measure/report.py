# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The results of a measurement: one row per run (CSV), and the tables that compare the arms."""

from __future__ import annotations

import csv
import statistics
from dataclasses import asdict, dataclass, fields
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path


@dataclass(frozen=True)
class Row:
    """The result of one run."""

    task: str
    arm: str
    run: int
    model: str
    #: `ok`, or what went wrong with the agent (`timeout`, `exit 1`, ...)
    status: str
    solved: bool
    turns: int
    seconds: float
    output_tokens: int
    first_context: int
    context_growth: int
    server_calls: int
    native_python_edits: int
    tool_errors: int
    #: tokens of all requests of the run, and its cost in US dollars as Claude Code reports it (0 in files written by older versions)
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    #: what the first request read from the cache and wrote to it (a cold cache there makes a run dearer, whatever the tools do)
    first_cache_read_tokens: int = 0
    first_cache_write_tokens: int = 0


COLUMNS = tuple(field.name for field in fields(Row))


def append(path: Path, row: Row) -> None:
    """Add a row to the CSV file; the header is written with the first row."""
    fresh = not path.is_file()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        if fresh:
            writer.writeheader()
        writer.writerow(asdict(row))


def read(path: Path) -> list[Row]:
    """Read the rows of a CSV file written by `append`; none when the file does not exist."""
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return [
            Row(
                task=item["task"],
                arm=item["arm"],
                run=int(item["run"]),
                model=item["model"],
                status=item["status"],
                solved=item["solved"] == "True",
                turns=int(item["turns"]),
                seconds=float(item["seconds"]),
                output_tokens=int(item["output_tokens"]),
                first_context=int(item["first_context"]),
                context_growth=int(item["context_growth"]),
                server_calls=int(item["server_calls"]),
                native_python_edits=int(item["native_python_edits"]),
                tool_errors=int(item["tool_errors"]),
                input_tokens=int(item.get("input_tokens") or 0),
                cache_read_tokens=int(item.get("cache_read_tokens") or 0),
                cache_write_tokens=int(item.get("cache_write_tokens") or 0),
                cost_usd=float(item.get("cost_usd") or 0),
                first_cache_read_tokens=int(item.get("first_cache_read_tokens") or 0),
                first_cache_write_tokens=int(
                    item.get("first_cache_write_tokens") or 0
                ),
            )
            for item in csv.DictReader(handle)
        ]


def _range(values: Sequence[float]) -> str:
    """Return the mean of values, with the range in brackets when they differ."""
    low, high = min(values), max(values)
    mean = f"{statistics.mean(values):.1f}"
    return mean if low == high else f"{mean} ({low:g}-{high:g})"


def _line(arm: str, rows: Sequence[Row]) -> str:
    """Return the table line of one arm."""
    solved = sum(row.solved for row in rows)
    growth = statistics.mean(row.context_growth for row in rows) / 1000
    return (
        f"| {arm} | {len(rows)} | {solved} | {_range([row.turns for row in rows])} "
        f"| {statistics.mean(row.seconds for row in rows):.1f} "
        f"| {statistics.mean(row.output_tokens for row in rows):,.0f} | {growth:.1f}k "
        f"| {statistics.mean(row.server_calls for row in rows):.1f} "
        f"| ${statistics.mean(row.cost_usd for row in rows):.3f} "
        f"| {statistics.mean(row.first_cache_read_tokens for row in rows) / 1000:.1f}k |"
    )


def summary(rows: Iterable[Row]) -> str:
    """Return one table per task, with a line per arm; the means are over the runs of an arm."""
    tasks: dict[str, dict[str, list[Row]]] = {}
    for row in rows:
        tasks.setdefault(row.task, {}).setdefault(row.arm, []).append(row)
    blocks = []
    for task, arms in tasks.items():
        lines = [
            f"### {task}",
            "",
            "| Arm | Runs | Solved | Turns, mean (range) | Seconds, mean | Output tokens, mean | Context growth, mean | Server calls, mean | Cost, mean | Cache read at first request, mean |",
            "|---|---|---|---|---|---|---|---|---|---|",
            *(_line(arm, items) for arm, items in arms.items()),
        ]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
