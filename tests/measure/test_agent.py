# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The command and the server configuration of one run."""

from __future__ import annotations

import json
from pathlib import Path

from fachwerk_mcp.measure import agent


def test_the_arm_without_the_server_has_no_configuration() -> None:
    assert agent.server_config(agent.OWN, Path("/state")) is None


def test_the_arms_with_the_server_differ_in_always_load(tmp_path: Path) -> None:
    always = json.loads(agent.server_config(agent.ALWAYS, tmp_path) or "")
    on_demand = json.loads(agent.server_config(agent.ON_DEMAND, tmp_path) or "")
    entry = always["mcpServers"]["fachwerk"]
    assert entry["alwaysLoad"] is True
    assert "alwaysLoad" not in on_demand["mcpServers"]["fachwerk"]
    assert entry["env"]["XDG_STATE_HOME"] == str(tmp_path / "state")
    assert entry["env"]["XDG_CACHE_HOME"] == str(tmp_path / "cache")
    assert entry["env"]["XDG_CONFIG_HOME"] == str(tmp_path / "config")


def test_a_named_server_replaces_the_command_of_the_entry(tmp_path: Path) -> None:
    text = agent.server_config(agent.ALWAYS, tmp_path, "/opt/old/fachwerk-mcp")
    entry = json.loads(text or "")["mcpServers"]["fachwerk"]
    assert entry["command"] == "/opt/old/fachwerk-mcp"
    assert entry["args"] == ["stdio"]
    assert entry["alwaysLoad"] is True
    assert entry["env"]["XDG_STATE_HOME"] == str(tmp_path / "state")


def test_the_command_limits_tools_settings_and_budget(tmp_path: Path) -> None:
    config = tmp_path / "mcp.json"
    words = agent.command(
        "Do it.",
        model="haiku",
        arm=agent.ALWAYS,
        allow=("Bash(pytest:*)",),
        config=config,
        budget=1.5,
    )
    assert words[:3] == ["claude", "-p", "Do it."]
    assert words[words.index("--model") + 1] == "haiku"
    assert words[words.index("--max-budget-usd") + 1] == "1.5"
    assert words[words.index("--setting-sources") + 1] == "project"
    tools = words[words.index("--allowedTools") + 1].split(",")
    assert tools == [
        "Read",
        "Grep",
        "Glob",
        "Edit",
        "Write",
        "Bash(pytest:*)",
        "mcp__fachwerk",
    ]
    assert "--strict-mcp-config" in words
    assert words[words.index("--mcp-config") + 1] == str(config)


def test_the_own_arm_does_not_allow_the_server() -> None:
    words = agent.command(
        "x", model="sonnet", arm=agent.OWN, allow=(), config=None, budget=2
    )
    assert "mcp__fachwerk" not in words[words.index("--allowedTools") + 1]
    assert "--mcp-config" not in words


def test_a_program_that_cannot_be_started_is_a_status(tmp_path: Path) -> None:
    output, status = agent.run(["no-such-program-here"], tmp_path, 5)
    assert output == ""
    assert status.startswith("cannot start claude")


def test_a_run_that_takes_too_long_keeps_its_partial_output(tmp_path: Path) -> None:
    output, status = agent.run(["sh", "-c", "echo partial; sleep 5"], tmp_path, 0.5)
    assert status == "timeout"
    assert output in ("", "partial\n")


def test_the_exit_status_of_the_agent_is_a_status(tmp_path: Path) -> None:
    assert agent.run(["sh", "-c", "echo out; exit 3"], tmp_path, 5) == (
        "out\n",
        "exit 3",
    )
