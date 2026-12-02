# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The ground truth of the harness: the checking chain run as a person would run it, on the file on disk.

The gate checks a candidate text through standard input and its own work process; the truth runs every tool of the chain as a command (`black --check file`, `bandit ... file`,
`ruff check file`, `flake8 file`, `pylint file`, `mypy file`) on a file that has been written. Under the `recommended` profile the tools get the configuration rendered from the
recommended policy, under `project` the options of the project's own check commands and its own configuration files. A finding is `(tool, rule code)`; the position and the
text do not matter, only whether a rule is broken and how often.
"""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404
import sys
from collections import Counter
from typing import TYPE_CHECKING

from fachwerk_mcp.code import chain_run

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.code.gate_profile import GatePlan

TOOL_SECONDS = 300
#: the per-write run leaves out what needs the whole project
PYLINT_SCOPE = "--disable=duplicate-code,cyclic-import"
Findings = Counter[tuple[str, str]]


def _run(
    argv: list[str], root: Path, seconds: int = TOOL_SECONDS
) -> subprocess.CompletedProcess[str]:
    """Run a command in the project's folder; a run that cannot finish is an error of the harness, not a result."""
    # a list of arguments built here, no shell
    return subprocess.run(  # noqa: S603  # nosec B603
        argv,
        cwd=root,
        capture_output=True,
        text=True,
        timeout=seconds,
        check=False,
        env={
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "NO_COLOR": "1",
        },
    )


def _json_after_noise(text: str, opener: str) -> object:
    """Return the JSON in a tool's output (bandit prints log lines before it)."""
    start = text.find(opener)
    return json.loads(text[start:]) if start >= 0 else None


# one branch per tool of the chain: a dispatch, kept in one place on purpose
def run_tool(  # noqa: C901, PLR0912  # pylint: disable=too-many-branches
    plan: GatePlan,
    tool: str,
    rel: str,
    python: str,
    scratch: Path,
    *,
    scope: str = "file",
) -> Findings:
    """Run one tool of the chain on a file on disk and return its findings as `(tool, code)` counts."""
    root = plan.root
    policy = plan.policy_of(tool)
    command = plan.command(tool, rel)
    options = list(command.options) if command and policy == "project" else []
    configs = plan.configs(rel) if policy == "recommended" else {}
    found: Findings = Counter()
    py = sys.executable if policy == "recommended" else python
    if tool == "black":
        extra = ["--config", str(configs["black"])] if configs else []
        done = _run([py, "-m", "black", "--check", "--quiet", *extra, rel], root)
        if done.returncode == 1:
            found[(tool, "reformat")] += 1
        elif done.returncode:
            found[(tool, f"error {done.returncode}")] += 1
    elif tool == "isort":
        done = _run(
            [
                py,
                "-m",
                "isort",
                "--check-only",
                "--settings-file",
                str(configs["isort"]),
                rel,
            ],
            root,
        )
        if done.returncode:
            found[(tool, "unsorted")] += 1
    elif tool == "ruff":
        extra = ["--config", str(configs["ruff"])] if configs else options
        done = _run(
            [
                py,
                "-m",
                "ruff",
                "check",
                *extra,
                "--no-cache",
                "--output-format=json",
                rel,
            ],
            root,
        )
        for item in _json_after_noise(done.stdout, "[") or []:  # type: ignore[attr-defined]
            found[(tool, str(item.get("code") or "invalid-syntax"))] += 1
    elif tool == "flake8":
        extra = ["--config", str(configs["flake8"])] if configs else options
        done = _run([py, "-m", "flake8", *extra, "--format=%(code)s", rel], root)
        for code in done.stdout.split():
            found[(tool, code)] += 1
    elif tool == "bandit":
        extra = ["-c", str(configs["bandit"])] if configs else options
        done = _run([py, "-m", "bandit", "-q", "-f", "json", *extra, rel], root)
        data = _json_after_noise(done.stdout, "{")
        for item in data.get("results", []) if isinstance(data, dict) else []:
            found[(tool, str(item["test_id"]))] += 1
    elif tool == "pylint":
        extra = ["--rcfile", str(configs["pylint"])] if configs else options
        disable = [PYLINT_SCOPE] if scope == "file" else []
        hook = _site_hook(plan.python, root) if configs else []
        done = _run(
            [
                py,
                "-m",
                "pylint",
                *extra,
                *hook,
                *disable,
                "--persistent=n",
                "--score=n",
                "--reports=n",
                "--output-format=json",
                rel,
            ],
            root,
        )
        for item in json.loads(done.stdout) if done.stdout.strip() else []:
            found[(tool, str(item["message-id"]))] += 1
    elif tool == "mypy":
        extra = ["--config-file", str(configs["mypy"])] if configs else []
        done = _run(
            [
                py,
                "-m",
                "mypy",
                *extra,
                "--python-executable",
                python,
                "--cache-dir",
                str(scratch / "mypy-cache"),
                "--no-error-summary",
                "--show-error-codes",
                "--no-pretty",
                rel,
            ],
            root,
        )
        # some configurations make mypy report on the standard error stream
        for row in (done.stdout + "\n" + done.stderr).splitlines():
            if ": error:" in row and row.startswith(rel) and row.endswith("]"):
                found[(tool, row.rsplit("[", 1)[1].rstrip("]"))] += 1
            elif ": error:" in row and row.startswith(rel):
                found[(tool, "mypy")] += 1
    return found


def _site_hook(python: str, root: Path) -> list[str]:
    """Return the `--init-hook` that lets the server's pylint see the project's packages (the same idea as in the gate, written out here)."""
    paths = chain_run.project_site_packages(python, root)
    return (
        [f"--init-hook=import sys; sys.path.extend({json.dumps(paths)})"]
        if paths
        else []
    )


def chain_tools(plan: GatePlan, rel: str) -> list[str]:
    """Return the tools of the chain that check this file under the plan (the tools the profile uses, where the project's own commands cover the file)."""
    tools = ["black", "isort", "ruff", "flake8", "pylint", "mypy", "bandit"]
    return [
        t
        for t in tools
        if plan.policy_of(t) in {"recommended", "project"}
        and plan.in_scope(t, rel)
        and not (
            t == "isort"
            and plan.policy_of(t) == "project"
            and "isort" not in plan.tool_tables
        )
    ]


def run_chain(
    plan: GatePlan, rel: str, python: str, scratch: Path, *, scope: str = "file"
) -> Findings:
    """Run the whole chain on a file on disk: the findings of every tool the plan uses for it."""
    total: Findings = Counter()
    for tool in chain_tools(plan, rel):
        total.update(run_tool(plan, tool, rel, python, scratch, scope=scope))
    return total


def new_findings(candidate: Findings, baseline: Findings) -> Findings:
    """Return what the candidate has that the baseline does not (per tool and rule, counts subtracted)."""
    return candidate - baseline
