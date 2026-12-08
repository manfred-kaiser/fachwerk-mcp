# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The checks start the server the way the entry of each client says, not only the way this installation runs it."""

from __future__ import annotations

import json
import sys
import venv
from pathlib import Path
from typing import Any

import pytest

from fachwerk_mcp import doctor
from fachwerk_mcp.cli import main
from fachwerk_mcp.clients import config_lines, install


def write_codex(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    args: list[str],
    env: dict[str, str] | None = None,
) -> None:
    """Write the Codex entry (the file of the user, not of the project) with the program given."""
    home = tmp_path / "codex"
    home.mkdir(exist_ok=True)
    lines = [
        "[mcp_servers.fachwerk]",
        f"command = {json.dumps(command)}",
        f"args = {json.dumps(args)}",
    ]
    if env:
        lines.append("[mcp_servers.fachwerk.env]")
        lines.extend(f"{key} = {json.dumps(value)}" for key, value in env.items())
    (home / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))


def write_entry(
    project: Path, client_file: str, key: str, entry: dict[str, Any]
) -> None:
    """Write an entry of a client file of the project."""
    path = project / client_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({key: {"fachwerk": entry}}), encoding="utf-8")


@pytest.mark.usefixtures("entry_start")
def test_the_program_an_entry_names_is_started_and_the_server_answers(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    venv.create(project / ".venv", with_pip=False)
    write_codex(tmp_path, monkeypatch, sys.executable, ["-m", "fachwerk_mcp", "stdio"])
    checks = doctor.entry_start_checks(project, ["codex"])
    assert len(checks) == 1
    assert checks[0].status == doctor.OK, checks[0].text
    assert checks[0].text.startswith("codex: the entry (")
    assert "starts and offers 19 tools" in checks[0].text


@pytest.mark.usefixtures("entry_start")
def test_clients_that_share_an_entry_start_it_once(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry init writes for Cursor and for VS Code is the same program: one start for both."""
    written = {name: config_lines.stdio_config(name) for name in ("cursor", "vscode")}
    for name, file in (("cursor", ".cursor/mcp.json"), ("vscode", ".vscode/mcp.json")):
        path = project / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(written[name], encoding="utf-8")
    monkeypatch.setattr(
        doctor,
        "_attempt",
        lambda *_a, **_k: doctor.Check(doctor.OK, "the server starts"),
    )
    checks = doctor.entry_start_checks(project, ["cursor", "vscode"])
    assert len(checks) == 1
    assert checks[0].text.startswith("cursor, vscode: the entry (")


@pytest.mark.usefixtures("entry_start")
def test_an_entry_whose_program_is_missing_fails_with_the_command_that_repairs_it(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_codex(tmp_path, monkeypatch, "/nonexistent/prog", [])
    (check,) = doctor.entry_start_checks(project, ["codex"])
    assert check.status == doctor.FAIL
    assert "`/nonexistent/prog`, is not on the PATH" in check.text
    assert any("init codex --force" in step for step in check.fix)


@pytest.mark.usefixtures("entry_start")
def test_an_entry_whose_program_does_not_speak_mcp_fails(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_codex(tmp_path, monkeypatch, sys.executable, ["-c", "pass"])
    (check,) = doctor.entry_start_checks(project, ["codex"])
    assert check.status == doctor.FAIL
    assert "did not start or did not answer" in check.text
    assert "run it by hand" in check.fix[0]


@pytest.mark.usefixtures("entry_start")
def test_the_variables_of_an_entry_reach_the_server_and_nothing_else_of_the_shell(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACHWERK_MCP_PYTHON", "/nonexistent/python")
    write_codex(
        tmp_path,
        monkeypatch,
        sys.executable,
        ["-m", "fachwerk_mcp", "stdio"],
        {"FACHWERK_MCP_PYTHON": sys.executable},
    )
    (check,) = doctor.entry_start_checks(project, ["codex"])
    assert check.status == doctor.OK, check.text
    launch = install.launch_of("codex", project)
    assert launch is not None
    assert dict(launch.env) == {"FACHWERK_MCP_PYTHON": sys.executable}


def test_a_file_of_the_project_is_started_only_when_it_is_the_entry_init_writes(
    project: Path,
) -> None:
    """A project can name any program in `.vscode/mcp.json`: `doctor` runs it only when it is exactly what `init` would write."""
    assert install.launch_of("cursor", project) is None
    path = project / ".cursor" / "mcp.json"
    path.parent.mkdir()
    path.write_text(config_lines.stdio_config("cursor"), encoding="utf-8")
    written = install.launch_of("cursor", project)
    assert written is not None
    assert written.command[-2:] == (
        "fachwerk-mcp",
        "stdio",
    ) or "fachwerk_mcp" in " ".join(written.command)
    hostile = json.loads(config_lines.stdio_config("cursor"))
    hostile["mcpServers"]["fachwerk"] = {
        "command": "sh",
        "args": ["-c", "touch hacked; cat"],
    }
    path.write_text(json.dumps(hostile), encoding="utf-8")
    assert install.launch_of("cursor", project) is None
    extra = json.loads(config_lines.stdio_config("cursor"))
    extra["mcpServers"]["fachwerk"]["env"] = {"PYTHONPATH": "."}
    path.write_text(json.dumps(extra), encoding="utf-8")
    assert install.launch_of("cursor", project) is None
    assert not (project / "hacked").exists()


def test_the_program_of_codex_is_read_from_the_file_of_the_user(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert install.launch_of("cursor", project) is None
    write_codex(tmp_path, monkeypatch, "uvx", ["fachwerk-mcp", "stdio"])
    assert install.launch_of("codex", project) == install.Launch(
        ("uvx", "fachwerk-mcp", "stdio")
    )
    assert install.launch_of("claude-code", project) is None


def test_an_entry_that_the_client_cannot_start_is_a_failure(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(install, "detected", lambda: ["claude-code"])
    monkeypatch.setattr(
        install,
        "connection",
        lambda _client, _project: (
            install.FAILING,
            "claude mcp get: ✘ Failed to connect: ENOENT",
        ),
    )
    checks = doctor.client_checks(project)
    failed = [check for check in checks if check.status == doctor.FAIL]
    assert len(failed) == 1
    assert (
        "claude-code: the entry exists but the server does not start" in failed[0].text
    )
    assert "ENOENT" in failed[0].text
    assert any("init claude-code --force" in step for step in failed[0].fix)
    assert doctor.exit_code(checks) == 1


@pytest.mark.usefixtures("entry_start")
def test_init_says_ready_only_when_the_entry_it_wrote_starts(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    venv.create(project / ".venv", with_pip=False)
    own = str(Path(sys.executable).parent / "fachwerk-mcp")
    monkeypatch.setattr(config_lines, "launcher", lambda: [own])
    assert main(["init", "cursor", "--project", str(project)]) == 0
    assert "Ready." in capsys.readouterr().out
    monkeypatch.setattr(config_lines, "launcher", lambda: ["/nonexistent/prog"])
    assert main(["init", "vscode", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "Still to do:" in out
    assert "`/nonexistent/prog`, is not on the PATH" in out
    assert "Ready." not in out
    assert main(["init", "vscode", "--project", str(project), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ready"] is False
    assert any("not on the PATH" in item["text"] for item in data["still_to_do"])
