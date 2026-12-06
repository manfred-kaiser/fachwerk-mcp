# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Run the planned runs: a working copy per run, the agent, the check of the result, one row per run."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.measure import agent, report, stream, workspace
from fachwerk_mcp.measure.tasks import MeasureError

if TYPE_CHECKING:
    from collections.abc import Callable

    from fachwerk_mcp.measure.tasks import Task, TaskFile

CSV_NAME = "runs.csv"
SUMMARY_NAME = "summary.md"
ANSWER_VARIABLE = "FACHWERK_MEASURE_ANSWER"


@dataclass(frozen=True)
class Options:
    """What the user asked for."""

    project: Path
    out: Path
    model: str
    arms: tuple[str, ...]
    runs: int
    #: the most one run may spend (a limit of Claude Code, not a result)
    budget: float
    #: the most seconds one run of the agent may take
    seconds: float


Plan = list[tuple[int, "Task", str]]


def plan(tasks: TaskFile, options: Options) -> Plan:
    """Return the runs in the order they are made: every task and arm once, then again, so that an interrupted measurement is still balanced."""
    return [
        (number, task, arm)
        for number in range(1, options.runs + 1)
        for task in tasks.tasks
        for arm in options.arms
    ]


def _prepared(project: Path, folder: Path, task: Task) -> Path:
    """Copy the project to a new folder in `folder` and prepare it for the task; return the copy."""
    target = folder / "project"
    workspace.prepare(project, target)
    if task.setup and workspace.run_command(task.setup, target) != 0:
        msg = f"the setup of task `{task.name}` failed: {' '.join(task.setup)}"
        raise MeasureError(msg)
    return target


def _checked(task: Task, target: Path, answer: str, folder: Path) -> bool:
    """Run the check of a task on the result; a task without a check counts as solved."""
    if not task.check:
        return True
    answer_file = folder / "answer.txt"
    answer_file.write_text(answer, encoding="utf-8")
    code = workspace.run_command(
        task.check,
        target,
        environment={ANSWER_VARIABLE: str(answer_file)},
    )
    return code == 0


def preflight(tasks: TaskFile, project: Path) -> list[str]:
    """Return a warning for every task whose check already passes before the agent did anything (such a task measures nothing)."""
    warnings = []
    for task in tasks.tasks:
        if not task.check:
            warnings.append(
                f"task `{task.name}` has no check: every result counts as solved"
            )
            continue
        with tempfile.TemporaryDirectory() as folder:
            target = _prepared(project, Path(folder), task)
            if _checked(task, target, "", Path(folder)):
                warnings.append(
                    f"the check of task `{task.name}` passes before the agent did anything"
                )
    return warnings


def one_run(
    task: Task,
    arm: str,
    number: int,
    options: Options,
    allow: tuple[str, ...],
) -> report.Row:
    """Make one run in a working copy and return its row; the raw output of the agent is kept in the output folder."""
    with tempfile.TemporaryDirectory() as folder:
        scratch = Path(folder)
        target = _prepared(options.project, scratch, task)
        text = agent.server_config(arm, scratch / "server")
        config = None
        if text is not None:
            config = scratch / "mcp.json"
            config.write_text(text, encoding="utf-8")
        words = agent.command(
            task.prompt,
            model=options.model,
            arm=arm,
            allow=allow,
            config=config,
            budget=options.budget,
        )
        output, status = agent.run(words, target, options.seconds)
        raw = options.out / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        (raw / f"{task.name}-{arm}-{number}.jsonl").write_text(output, encoding="utf-8")
        metrics = stream.parse(output)
        solved = (
            status == "ok"
            and metrics.finished
            and _checked(task, target, metrics.answer, scratch)
        )
    return report.Row(
        task=task.name,
        arm=arm,
        run=number,
        model=options.model,
        status=status,
        solved=solved,
        turns=metrics.turns,
        seconds=metrics.seconds,
        output_tokens=metrics.output_tokens,
        first_context=metrics.first_context,
        context_growth=metrics.context_growth,
        server_calls=metrics.server_calls,
        native_python_edits=metrics.native_python_edits,
        tool_errors=metrics.tool_errors,
    )


def execute(
    tasks: TaskFile,
    options: Options,
    say: Callable[[str], None],
) -> list[report.Row]:
    """Make the planned runs that the CSV file of the output folder does not have yet, and return all rows; `say` gets one line per run."""
    options.out.mkdir(parents=True, exist_ok=True)
    csv_path = options.out / CSV_NAME
    rows = report.read(csv_path)
    done = {(row.task, row.arm, row.run) for row in rows}
    planned = plan(tasks, options)
    for index, (number, task, arm) in enumerate(planned, 1):
        label = f"[{index}/{len(planned)}] {task.name}, {arm}, run {number}"
        if (task.name, arm, number) in done:
            say(f"{label}: already in {CSV_NAME}, skipped")
            continue
        row = one_run(task, arm, number, options, tasks.allow)
        report.append(csv_path, row)
        rows.append(row)
        outcome = "solved" if row.solved else f"NOT solved ({row.status})"
        say(f"{label}: {outcome}, {row.turns} turns, {row.seconds:g} s")
    (options.out / SUMMARY_NAME).write_text(
        report.summary(rows) + "\n", encoding="utf-8"
    )
    return rows
