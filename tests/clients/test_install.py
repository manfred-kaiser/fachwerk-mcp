# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`fachwerk-mcp init`: the entry of each client is written once, never twice, and a file that cannot be edited safely is left alone."""

from __future__ import annotations

import json
import stat
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.clients import config_lines, install

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    return folder


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put a `claude` on the PATH that records its arguments and knows an entry once `add-json` ran; return the file with the record."""
    folder = tmp_path / "bin"
    folder.mkdir()
    record = tmp_path / "claude.log"
    marker = tmp_path / "claude.added"
    script = folder / "claude"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$PWD: $@" >> {record}\n'
        'case "$2" in\n'
        f"  get) [ -e {marker} ]; exit $? ;;\n"
        f"  add-json) touch {marker}; exit 0 ;;\n"
        f"  remove) rm -f {marker}; exit 0 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    return record


@pytest.mark.parametrize(
    ("client", "name", "key"),
    [
        ("cursor", ".cursor/mcp.json", "mcpServers"),
        ("vscode", ".vscode/mcp.json", "servers"),
        ("opencode", "opencode.jsonc", "mcp"),
    ],
)
def test_a_json_client_gets_its_file_once(
    project: Path, client: str, name: str, key: str
) -> None:
    first = install.configure(client, project)
    assert first.status == install.STATUS_DONE
    data = json.loads((project / name).read_text(encoding="utf-8"))
    assert key in data
    again = install.configure(client, project)
    assert again.status == install.STATUS_PRESENT
    assert json.loads((project / name).read_text(encoding="utf-8")) == data


def test_an_existing_json_file_keeps_everything_else(project: Path) -> None:
    path = project / ".cursor" / "mcp.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": 1}),
        encoding="utf-8",
    )
    assert install.configure("cursor", project).status == install.STATUS_DONE
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["mcpServers"]["other"] == {"command": "x"}
    assert data["theme"] == 1
    assert config_lines.SERVER_KEY in data["mcpServers"]


def test_a_stale_entry_is_replaced_only_with_force(project: Path) -> None:
    path = project / ".vscode" / "mcp.json"
    path.parent.mkdir()
    old = {"servers": {"fachwerk": {"type": "stdio", "command": "old", "args": []}}}
    path.write_text(json.dumps(old), encoding="utf-8")
    assert install.configure("vscode", project).status == install.STATUS_PRESENT
    assert json.loads(path.read_text(encoding="utf-8")) == old
    assert (
        install.configure("vscode", project, force=True).status == install.STATUS_DONE
    )
    entry = json.loads(path.read_text(encoding="utf-8"))["servers"]["fachwerk"]
    assert entry["command"] != "old"


def test_a_file_with_comments_is_not_edited_and_the_entry_is_printed(
    project: Path,
) -> None:
    path = project / "opencode.jsonc"
    text = '{\n  // my settings\n  "theme": "dark"\n}\n'
    path.write_text(text, encoding="utf-8")
    outcome = install.configure("opencode", project)
    assert outcome.status == install.STATUS_MANUAL
    assert '"mcp"' in outcome.text
    assert path.read_text(encoding="utf-8") == text


def test_a_dry_run_writes_nothing(project: Path) -> None:
    outcome = install.configure("cursor", project, dry_run=True)
    assert outcome.status == install.STATUS_DONE
    assert "would write" in outcome.text
    assert not (project / ".cursor").exists()


def test_codex_gets_its_table_appended_once(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "codex"
    home.mkdir()
    (home / "config.toml").write_text('model = "x"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert install.configure("codex", project).status == install.STATUS_DONE
    text = (home / "config.toml").read_text(encoding="utf-8")
    assert text.startswith('model = "x"\n')
    assert text.count("[mcp_servers.fachwerk]") == 1
    assert install.configure("codex", project).status == install.STATUS_PRESENT
    assert (home / "config.toml").read_text(encoding="utf-8") == text


def test_claude_code_is_connected_with_its_own_command(
    project: Path, fake_claude: Path
) -> None:
    first = install.configure("claude-code", project)
    assert first.status == install.STATUS_DONE
    log = fake_claude.read_text(encoding="utf-8")
    assert f"{project}: mcp get fachwerk" in log
    assert f"{project}: mcp add-json fachwerk " in log
    assert log.rstrip().endswith('"alwaysLoad": true}')
    assert install.configure("claude-code", project).status == install.STATUS_PRESENT
    assert log.count("mcp add-json") == 1


def test_claude_code_for_every_project_uses_the_user_scope(
    project: Path, fake_claude: Path
) -> None:
    install.configure("claude-code", project, user=True)
    assert "mcp add-json --scope user fachwerk " in fake_claude.read_text(
        encoding="utf-8"
    )


def test_force_replaces_the_entry_of_claude_code(
    project: Path, fake_claude: Path
) -> None:
    install.configure("claude-code", project)
    outcome = install.configure("claude-code", project, force=True)
    assert outcome.status == install.STATUS_DONE
    log = fake_claude.read_text(encoding="utf-8")
    assert "mcp remove fachwerk" in log
    assert log.count("mcp add-json") == 2


def test_claude_code_without_the_program_gets_the_command_to_run(
    project: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    outcome = install.configure("claude-code", project)
    assert outcome.status == install.STATUS_MANUAL
    assert "claude mcp add-json fachwerk " in outcome.text
    assert '"alwaysLoad": true' in outcome.text


@pytest.mark.usefixtures("fake_claude")
def test_the_clients_found_are_those_with_a_program_on_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "claude-code" in install.detected()
    only = tmp_path / "only"
    only.mkdir()
    (only / "codex").write_text("#!/bin/sh\n", encoding="utf-8")
    (only / "codex").chmod(0o755)
    monkeypatch.setenv("PATH", str(only))
    assert install.detected() == ["codex"]


def test_an_unknown_client_is_an_error(project: Path) -> None:
    with pytest.raises(ValueError, match="unknown client"):
        install.configure("emacs", project)
