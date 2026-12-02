# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The hint and hook template for Claude Code: the hook stops a read of a whole Python file and nothing else."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import TYPE_CHECKING, Any

import pytest

from fachwerk_mcp.clients import hook_template

if TYPE_CHECKING:
    from pathlib import Path


def run_hook(
    tmp_path: Path, payload: dict[str, Any]
) -> subprocess.CompletedProcess[str]:
    script = tmp_path / "hook.py"
    script.write_text(hook_template.hook_script("fachwerk"), encoding="utf-8")
    return subprocess.run(  # noqa: S603 - the interpreter running the tests runs the hook script
        [sys.executable, "-I", str(script)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_the_hook_stops_a_whole_python_file(tmp_path: Path) -> None:
    stopped = run_hook(
        tmp_path, {"tool_name": "Read", "tool_input": {"file_path": "/p/a.py"}}
    )
    assert stopped.returncode == 2
    assert "mcp__fachwerk__code_outline" in stopped.stderr
    assert "mcp__fachwerk__code_read_symbol" in stopped.stderr


@pytest.mark.parametrize(
    "payload",
    [
        {"tool_name": "Read", "tool_input": {"file_path": "/p/a.py", "limit": 20}},
        {"tool_name": "Read", "tool_input": {"file_path": "/p/a.py", "offset": 5}},
        {"tool_name": "Read", "tool_input": {"file_path": "/p/notes.md"}},
        {"tool_name": "Grep", "tool_input": {"pattern": "x"}},
        {"tool_name": "Bash"},
    ],
)
def test_the_hook_lets_everything_else_pass(
    tmp_path: Path, payload: dict[str, Any]
) -> None:
    assert run_hook(tmp_path, payload).returncode == 0


def test_the_template_has_three_parts_and_valid_settings() -> None:
    text = hook_template.render("fachwerk")
    for marker in ("1. Hint text", "2. Hook script", "3. Entry"):
        assert marker in text
    settings = json.loads(hook_template.hook_settings())
    entry = settings["hooks"]["PreToolUse"][0]
    assert entry["matcher"] == "Read"
    assert hook_template.HOOK_FILE in entry["hooks"][0]["command"]
    compile(hook_template.hook_script("fachwerk"), "hook.py", "exec")


def test_the_tool_names_follow_the_server_name() -> None:
    assert hook_template.tool_prefix("work") == "mcp__work__"
    assert "mcp__work__code_outline" in hook_template.hook_script("work")
    assert "{prefix}" not in hook_template.hook_script("work")
    assert "{server}" not in hook_template.render("work")


def test_the_template_is_english() -> None:
    text = hook_template.render()
    assert "Hint text" in text
    assert "Nothing of this" in text
