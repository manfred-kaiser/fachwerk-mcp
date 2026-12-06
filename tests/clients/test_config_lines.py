# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The configuration lines for the clients: every one parses and runs the right command."""

from __future__ import annotations

import json
import shlex
import shutil
import sys
import tomllib
from typing import TYPE_CHECKING, Any

import pytest

from fachwerk_mcp import cli
from fachwerk_mcp.clients import config_lines as cl

if TYPE_CHECKING:
    from pathlib import Path

JSON_CLIENTS = ("cursor", "vscode", "zed")
SCRIPT = "/opt/venv/bin/fachwerk-mcp"


@pytest.fixture(autouse=True)
def _uvx_is_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the tests with `uvx` on the PATH (the tests of the fallback change this)."""
    monkeypatch.setattr(
        shutil, "which", lambda name: f"/usr/bin/{name}" if name == "uvx" else None
    )


def servers(client: str, text: str) -> dict[str, Any]:
    """Return the entry of the server out of a JSON or TOML configuration."""
    if client == "codex":
        return tomllib.loads(text)["mcp_servers"][cl.SERVER_KEY]  # type: ignore[no-any-return]
    if client == "opencode":
        return json.loads(text)["mcp"]["servers"][cl.SERVER_KEY]  # type: ignore[no-any-return]
    key = {"cursor": "mcpServers", "vscode": "servers", "zed": "context_servers"}[
        client
    ]
    return json.loads(text)[key][cl.SERVER_KEY]  # type: ignore[no-any-return]


def claude_entry(text: str) -> dict[str, Any]:
    """Return the JSON entry of a `claude mcp add-json fachwerk '<json>'` command."""
    words = shlex.split(text)
    assert words[:4] == ["claude", "mcp", "add-json", "fachwerk"]
    assert len(words) == 5
    entry = json.loads(words[4])
    assert isinstance(entry, dict)
    return entry


def test_the_six_clients_are_known() -> None:
    assert cl.CLIENTS == (
        "opencode",
        "claude-code",
        "codex",
        "cursor",
        "vscode",
        "zed",
    )
    assert set(cl.DESTINATIONS) == set(cl.CLIENTS)


@pytest.mark.parametrize("client", cl.CLIENTS)
@pytest.mark.parametrize("level", ["write", "read"])
def test_every_stdio_line_is_valid_and_runs_the_command(
    client: str, level: str
) -> None:
    text = cl.stdio_config(client, level)
    expected = ["uvx", "fachwerk-mcp", "stdio"] + (
        [] if level == "write" else ["--level", level]
    )
    if client == "claude-code":
        entry = claude_entry(text)
        assert [entry["command"], *entry["args"]] == expected
        assert entry["type"] == "stdio"
        assert entry["alwaysLoad"] is True
        return
    entry = servers(client, text)
    if client == "opencode":
        assert entry["type"] == "local"
        assert entry["command"] == expected
        return
    assert [entry["command"], *entry["args"]] == expected
    if client == "vscode":
        assert entry["type"] == "stdio"


@pytest.mark.parametrize("client", cl.CLIENTS)
def test_every_http_line_is_valid_and_points_to_the_daemon(client: str) -> None:
    text = cl.http_config(client, "http://127.0.0.1:9000/mcp", "tk-123")
    if client == "claude-code":
        entry = claude_entry(text)
        assert entry == {
            "type": "http",
            "url": "http://127.0.0.1:9000/mcp",
            "headers": {"Authorization": "Bearer tk-123"},
            "alwaysLoad": True,
        }
        return
    entry = servers(client, text)
    assert entry["url"] == "http://127.0.0.1:9000/mcp"
    if client == "codex":
        assert entry["bearer_token_env_var"] == cl.TOKEN_ENV
        assert "tk-123" not in text
    else:
        assert entry["headers"] == {"Authorization": "Bearer tk-123"}
    if client == "vscode":
        assert entry["type"] == "http"
    if client == "opencode":
        assert entry["type"] == "remote"
        assert entry["oauth"] is False


@pytest.mark.parametrize("client", cl.CLIENTS)
def test_the_http_line_without_a_token_holds_a_placeholder(client: str) -> None:
    text = cl.http_config(client)
    assert cl.DEFAULT_URL in text
    if client != "codex":
        assert cl.TOKEN_PLACEHOLDER in text


def test_the_default_level_adds_no_flag() -> None:
    assert cl.stdio_command() == ["uvx", "fachwerk-mcp", "stdio"]
    assert "--level" not in cl.stdio_config("cursor")
    assert "--level" in cl.stdio_config("cursor", "read")


@pytest.mark.parametrize("client", cl.CLIENTS)
def test_project_roots_are_written_into_the_stdio_entry(client: str) -> None:
    text = cl.stdio_config(client, "write", ["/work/app", "/work/lib"])
    assert text.count("--root") == 2
    assert "/work/app" in text
    assert "/work/lib" in text


def test_no_roots_leave_the_command_as_it_was() -> None:
    assert cl.stdio_command("read", []) == cl.stdio_command("read")
    assert cl.stdio_command("write", ["/a"])[-2:] == ["--root", "/a"]


def test_the_serve_command() -> None:
    assert cl.serve_command() == ["fachwerk-mcp", "serve"]
    assert cl.serve_command("0.0.0.0", 9000) == [
        "fachwerk-mcp",
        "serve",
        "--host",
        "0.0.0.0",
        "--port",
        "9000",
    ]


def test_an_unknown_client_is_refused() -> None:
    for call in (cl.stdio_config, cl.http_config, cl.destination):
        with pytest.raises(ValueError, match="unknown client"):
            call("emacs")


def test_no_line_mentions_the_old_names() -> None:
    for client in cl.CLIENTS:
        for text in (
            cl.stdio_config(client),
            cl.http_config(client),
            cl.destination(client),
        ):
            assert "manage.py" not in text
            assert "--drafts" not in text


def _without_uvx(monkeypatch: pytest.MonkeyPatch, script: str | None) -> None:
    # the interpreter of the test lies elsewhere, so the script next to it does not exist and the one on the PATH counts
    monkeypatch.setattr(sys, "executable", "/nonexistent/bin/python3")
    monkeypatch.setattr(
        shutil, "which", lambda name: script if name == "fachwerk-mcp" else None
    )


@pytest.mark.parametrize("client", cl.CLIENTS)
def test_without_uvx_the_entry_runs_the_installed_script(
    client: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _without_uvx(monkeypatch, SCRIPT)
    text = cl.stdio_config(client, "read")
    expected = [SCRIPT, "stdio", "--level", "read"]
    assert "uvx" not in text
    if client == "claude-code":
        entry = claude_entry(text)
        assert [entry["command"], *entry["args"]] == expected
    elif client == "opencode":
        assert servers(client, text)["command"] == expected
    else:
        entry = servers(client, text)
        assert [entry["command"], *entry["args"]] == expected
    assert cl.launcher_note() == f"uvx not found, using {SCRIPT}"


def test_without_uvx_and_without_a_script_on_the_path_the_script_next_to_python_is_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _without_uvx(monkeypatch, None)
    monkeypatch.setattr(sys, "executable", "/opt/venv/bin/python3")
    assert cl.stdio_command() == [SCRIPT, "stdio"]


def test_the_script_next_to_the_running_python_wins_over_another_installation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    folder = tmp_path / "venv" / "bin"
    folder.mkdir(parents=True)
    own = folder / "fachwerk-mcp"
    own.write_text("#!/bin/sh\n", encoding="utf-8")
    _without_uvx(monkeypatch, "/usr/local/bin/fachwerk-mcp")
    monkeypatch.setattr(sys, "executable", str(folder / "python3"))
    assert cl.stdio_command() == [str(own), "stdio"]


def test_with_uvx_there_is_no_note() -> None:
    assert cl.launcher_note() == ""
    assert cl.stdio_command() == ["uvx", "fachwerk-mcp", "stdio"]


def test_print_config_says_on_stderr_that_uvx_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _without_uvx(monkeypatch, SCRIPT)
    assert cli.main(["print-config", "cursor"]) == 0
    captured = capsys.readouterr()
    assert SCRIPT in captured.out
    assert f"uvx not found, using {SCRIPT}" in captured.err
