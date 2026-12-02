# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The test command the user set for a project wins over the detected one, and its targets follow the runner."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import helpers
from tests.toolbox.support_repo_tools import build

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("pytest", True),
        ("pytest -x -q", True),
        ("python -m pytest", True),
        ("python manage.py test", False),
        ("python -m unittest", False),
        ("tox", False),
        ("", False),
    ],
)
def test_pytest_is_told_from_the_other_runners(command: str, *, expected: bool) -> None:
    assert helpers.is_pytest(command) is expected


def test_the_command_of_the_user_wins_over_the_detected_one(tmp_path: Path) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    assert helpers.command_for_tests(tmp_path) == "pytest"
    assert (
        helpers.command_for_tests(tmp_path, "python -m unittest")
        == "python -m unittest"
    )
    assert helpers.command_for_tests(tmp_path, "") == "pytest"


def test_run_tests_starts_the_command_the_user_set_with_targets_of_that_runner(
    tmp_path: Path,
) -> None:
    box = build(tmp_path / "proj")
    seen: list[str] = []

    def run(command: str) -> str:
        seen.append(command)
        return "Ran 1 test in 0s\n\nOK\n"

    box.runner = run
    box.test_override = "python -m unittest"
    box.run_tests("tests.test_x")
    assert seen == ["python -m unittest tests.test_x"]
    target = helpers.runner_target
    assert target("python -m unittest", "tests/test_x.py") == "tests.test_x"
    assert target("pytest -q", "tests/test_x.py") == "tests/test_x.py"
