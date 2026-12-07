# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""A project, a tasks file and a `claude` that stands in for Claude Code."""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

STREAM = (
    '{"type":"assistant","message":{"usage":{"input_tokens":10,"cache_read_input_tokens":990},'
    '"content":[{"type":"tool_use","name":"mcp__fachwerk__code_find_references","input":{}}]}}\n'
    '{"type":"result","num_turns":3,"duration_ms":2500,"usage":{"output_tokens":42},"result":"the answer"}\n'
)

TASKS = """
[[task]]
name = "write-marker"
prompt = "Create the file marker.txt."
check = "test -f marker.txt"

[[task]]
name = "answer"
prompt = "Say the answer."
check = ["sh", "-c", "grep -q 'the answer' \\"$FACHWERK_MEASURE_ANSWER\\""]
"""


def make_project(folder: Path) -> Path:
    """Return a small project with a virtual environment."""
    project = folder / "project"
    (project / ".venv").mkdir(parents=True)
    (project / "app.py").write_text("x = 1\n", encoding="utf-8")
    return project


def make_tasks(folder: Path, text: str = TASKS) -> Path:
    """Write a tasks file and return its path."""
    path = folder / "tasks.toml"
    path.write_text(text, encoding="utf-8")
    return path


def fake_claude(
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    body: str = "touch marker.txt\n",
    stream: str = STREAM,
) -> Path:
    """Put a `claude` on the PATH that records its arguments, runs `body` in the working copy and prints `stream`; return the record."""
    bin_folder = folder / "bin"
    bin_folder.mkdir()
    record = folder / "claude.log"
    script = bin_folder / "claude"
    (folder / "stream.jsonl").write_text(stream, encoding="utf-8")
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$PWD: $@" >> {record}\n'
        f"{body}"
        f"cat {folder / 'stream.jsonl'}\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_folder}:/usr/bin:/bin")
    return record


def fake_server(folder: Path, version: str = "9.9.9") -> Path:
    """Return a program that answers `--version` the way the server does; the arms with the server only name it in their configuration."""
    script = folder / "old-fachwerk" / "fachwerk-mcp"
    script.parent.mkdir()
    script.write_text(
        f'#!/bin/sh\necho "fachwerk-mcp {version}"\n',
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script
