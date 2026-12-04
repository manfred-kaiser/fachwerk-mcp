# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The command of the runner the user chose wins over the detected one in the hints, and the targets of the hints follow the runner."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import helpers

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


def test_the_targets_of_the_hints_follow_the_runner() -> None:
    target = helpers.runner_target
    assert target("python -m unittest", "tests/test_x.py") == "tests.test_x"
    assert target("pytest -q", "tests/test_x.py") == "tests/test_x.py"
