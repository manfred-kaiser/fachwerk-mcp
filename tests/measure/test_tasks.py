# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tasks file of `measure`."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.measure import tasks

if TYPE_CHECKING:
    from pathlib import Path


def write(folder: Path, text: str) -> Path:
    path = folder / "tasks.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_tasks_file_is_read(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        """
allow = ["Bash(pytest:*)"]

[[task]]
name = "callers"
prompt = "Name the callers of `parse`."
check = "python check.py --strict"

[[task]]
name = "rename-all"
prompt = "Rename `parse` to `read`."
setup = ["git", "apply", "seed.patch"]
check = ["pytest", "-q"]
""",
    )
    loaded = tasks.load(path)
    assert loaded.allow == ("Bash(pytest:*)",)
    first, second = loaded.tasks
    assert first.name == "callers"
    assert first.setup == ()
    assert first.check == ("python", "check.py", "--strict")
    assert second.setup == ("git", "apply", "seed.patch")
    assert second.check == ("pytest", "-q")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "no `[[task]]` table"),
        ("[[task]]\nname = 'a'\n", "`prompt` is missing"),
        ("[[task]]\nprompt = 'a'\n", "`name` is missing"),
        ("[[task]]\nname = 'A b'\nprompt = 'x'\n", "may have lower-case letters"),
        ("[[task]]\nname = 'a'\nprompt = '  '\n", "`prompt` is missing or empty"),
        ("[[task]]\nname = 'a'\nprompt = 'x'\ncheck = 3\n", "a text or a list"),
        ("[[task]]\nname = 'a'\nprompt = 'x'\ncheck = 'a \"b'\n", "cannot be read"),
        (
            "[[task]]\nname = 'a'\nprompt = 'x'\n[[task]]\nname = 'a'\nprompt = 'y'\n",
            "used twice",
        ),
        ("allow = 'Bash'\n[[task]]\nname = 'a'\nprompt = 'x'\n", "`allow` is a list"),
        ("this is = not [toml", "not valid TOML"),
    ],
)
def test_a_tasks_file_that_cannot_work_says_what_is_wrong(
    tmp_path: Path, text: str, message: str
) -> None:
    with pytest.raises(tasks.MeasureError, match=re.escape(message)):
        tasks.load(write(tmp_path, text))


def test_a_missing_tasks_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(tasks.MeasureError, match="cannot read"):
        tasks.load(tmp_path / "nothing.toml")
