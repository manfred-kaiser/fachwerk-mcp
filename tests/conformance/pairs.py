# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Pairwise tool conflicts: minimal texts on which two tools of the chain can demand opposite things, run through the gate of a project.

Each case is a new file; the answer says whether the gate wrote it, refused it (and for which rules), and whether it named a conflict between tools. A case where the gate
refuses without naming a tool conflict while the refusal comes from a rewrite of another tool would be a gap of the conflict detection.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fachwerk_mcp.code.gate import CodeGate

if TYPE_CHECKING:
    from pathlib import Path

HEAD = '"""Pair case."""\n\n'
CASES: dict[str, str] = {
    "black_vs_noqa_nosec": HEAD
    + 'import subprocess  # nosec B404\n\n\ndef run(command: list[str]) -> int:\n    """Run a fixed command."""\n    return subprocess.run(["git", "--version", "--build-options", command[0]], check=False).returncode  # noqa: S603  # nosec B603 B607\n',
    "black_vs_pylint_disable": HEAD
    + 'def pick(first: int, second: int, third: int, fourth: int, fifth: int, sixth: int, seventh: int) -> int:  # pylint: disable=too-many-arguments\n    """Pick."""\n    return first + second + third + fourth + fifth + sixth + seventh\n',
    "black_slice_vs_flake8_e203": HEAD
    + 'def tail(values: list[int], start: int) -> list[int]:\n    """Return the tail."""\n    return values[start + 1 :]\n',
    "black_operator_vs_flake8_w503": HEAD
    + 'def total(first_amount: int, second_amount: int, third_amount: int, fourth_amount: int, fifth_amount: int) -> int:\n    """Add."""\n    return first_amount + second_amount + third_amount + fourth_amount + fifth_amount + first_amount\n',
    "black_stub_vs_flake8_e704": HEAD
    + 'from typing import overload\n\n\n@overload\ndef scale(value: int) -> int: ...\n@overload\ndef scale(value: str) -> str: ...\n\n\ndef scale(value: int | str) -> int | str:\n    """Scale."""\n    return value\n',
    "import_order_isort_vs_ruff_i": HEAD
    + "import sys\nimport os\n\nPATH = os.sep + sys.platform\n",
    "bandit_and_ruff_both_s101": HEAD
    + 'def check(value: int) -> int:\n    """Check."""\n    assert value\n    return value\n',
    "long_string_black_vs_e501": HEAD
    + 'MESSAGE = "a very long message that black cannot split because it is one string literal and that goes on and on and on"\n',
}


@dataclass
class PairResult:
    """What the gate did with one case."""

    case: str
    written: bool
    rules: list[str]
    conflicts: list[str]
    tools: list[str]


def run(root: Path, profile: str, cache: Path) -> list[PairResult]:
    """Run every case through a gate of the project in `root` under the profile."""
    results: list[PairResult] = []
    for name, text in CASES.items():
        gate = CodeGate.from_config(
            root, sys.executable, None, overrides={"profile": profile}, cache_dir=cache
        )
        verdict = gate.check(f"pairs_{name}.py", "", text)
        results.append(
            PairResult(
                name,
                not verdict.blocked,
                sorted({f"{f.source}:{f.code}" for f in verdict.findings}),
                list(verdict.conflicts)
                or (["named"] if "Conflict between tools" in verdict.blocked else []),
                list(verdict.tools),
            )
        )
    return results


def emit(text: str) -> None:
    """Write a line to the standard output."""
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    project = sys.argv[1]
    for result in run(
        __import__("pathlib").Path(project),
        sys.argv[2] if len(sys.argv) > 2 else "recommended",
        __import__("pathlib").Path(sys.argv[3]),
    ):
        emit(
            f"{result.case}: {'written' if result.written else 'REFUSED'} {result.rules} conflicts={result.conflicts}"
        )
