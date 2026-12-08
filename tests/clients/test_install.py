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
    differs = install.configure("vscode", project)
    assert differs.status == install.STATUS_DIFFERS
    assert "--force" in differs.text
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
    assert outcome.status == install.STATUS_WOULD
    assert outcome.text == ".cursor/mcp.json"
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


def test_codex_is_not_edited_when_appending_would_make_invalid_toml(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "codex"
    home.mkdir()
    text = 'mcp_servers = { other = { command = "foo" } }\n'
    (home / "config.toml").write_text(text, encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert install.configure("codex", project).status == install.STATUS_MANUAL
    assert (home / "config.toml").read_text(encoding="utf-8") == text


def test_a_written_file_keeps_the_permissions_it_had(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "codex"
    home.mkdir()
    config = home / "config.toml"
    config.write_text('model = "x"\n', encoding="utf-8")
    config.chmod(0o644)
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert install.configure("codex", project).status == install.STATUS_DONE
    assert config.stat().st_mode & 0o777 == 0o644
    assert install.configure("cursor", project).status == install.STATUS_DONE
    assert (project / ".cursor" / "mcp.json").stat().st_mode & 0o777 == 0o644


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


def test_a_codex_table_that_differs_is_named_not_replaced(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "codex"
    home.mkdir()
    old = '[mcp_servers.fachwerk]\ncommand = "old"\nargs = []\n'
    (home / "config.toml").write_text(old, encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert install.connection("codex", project)[0] == install.DIFFERENT
    outcome = install.configure("codex", project)
    assert outcome.status == install.STATUS_DIFFERS
    assert (home / "config.toml").read_text(encoding="utf-8") == old


def test_the_entry_in_a_file_with_comments_is_still_found(project: Path) -> None:
    install.configure("cursor", project)
    path = project / ".cursor" / "mcp.json"
    path.write_text(
        "// my servers\n/* and more */\n" + path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    assert install.connection("cursor", project)[0] == install.CONNECTED


def test_a_file_that_cannot_be_written_gives_the_entry_to_add_by_hand(
    project: Path,
) -> None:
    project.chmod(0o555)
    try:
        if _can_write(project):
            pytest.skip("the folder stays writable (running as root)")
        outcome = install.configure("cursor", project)
    finally:
        project.chmod(0o755)
    assert outcome.status == install.STATUS_FAILED
    assert "add this to it yourself" in outcome.text
    assert not outcome.ok


def _can_write(folder: Path) -> bool:
    try:
        (folder / ".probe").touch()
    except OSError:
        return False
    (folder / ".probe").unlink()
    return True


def test_a_codex_file_with_the_server_in_another_form_is_not_appended_to(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "codex"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    text = '[mcp_servers]\nfachwerk = { command = "uvx", args = ["fachwerk-mcp"] }\n'
    (home / "config.toml").write_text(text, encoding="utf-8")
    assert install.configure("codex", project).status == install.STATUS_DIFFERS
    assert (home / "config.toml").read_text(encoding="utf-8") == text
    (home / "config.toml").write_text('mcp_servers = "x"\n', encoding="utf-8")
    assert install.configure("codex", project).status == install.STATUS_MANUAL
    assert install.connection("codex", project)[0] == install.UNKNOWN
    (home / "config.toml").write_bytes(b"\xff\xfe")
    assert install.configure("codex", project).status == install.STATUS_MANUAL
    assert install.connection("codex", project)[0] == install.UNKNOWN


def test_extra_keys_in_the_codex_table_still_count_as_connected(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "codex"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    install.configure("codex", project)
    path = home / "config.toml"
    path.write_text(
        path.read_text(encoding="utf-8") + "startup_timeout_sec = 60\n",
        encoding="utf-8",
    )
    assert install.connection("codex", project)[0] == install.CONNECTED
    assert install.configure("codex", project).status == install.STATUS_PRESENT


def test_a_file_with_comments_that_has_the_entry_counts_as_present(
    project: Path,
) -> None:
    install.configure("cursor", project)
    path = project / ".cursor" / "mcp.json"
    path.write_text(
        "// mine\n" + path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    assert install.configure("cursor", project).status == install.STATUS_PRESENT


def test_a_file_that_cannot_be_read_is_a_manual_step_not_a_crash(
    project: Path,
) -> None:
    path = project / ".cursor" / "mcp.json"
    path.parent.mkdir()
    path.write_text("{}", encoding="utf-8")
    path.chmod(0)
    try:
        if path.is_file() and _can_read(path):
            pytest.skip("the file stays readable (running as root)")
        outcome = install.configure("cursor", project)
    finally:
        path.chmod(0o644)
    assert outcome.status == install.STATUS_MANUAL


def _can_read(path: Path) -> bool:
    try:
        path.read_text(encoding="utf-8")
    except OSError:
        return False
    return True


def test_a_failed_write_leaves_no_temporary_file(project: Path) -> None:
    target = project / ".cursor" / "mcp.json"
    target.mkdir(parents=True)
    outcome = install.configure("cursor", project)
    assert outcome.status in (install.STATUS_FAILED, install.STATUS_MANUAL)
    assert not list((project / ".cursor").glob("*.tmp"))


def test_a_linked_file_is_changed_where_it_points_to(
    tmp_path: Path, project: Path
) -> None:
    real = tmp_path / "dotfiles" / "mcp.json"
    real.parent.mkdir()
    real.write_text("{}", encoding="utf-8")
    link = project / ".vscode" / "mcp.json"
    link.parent.mkdir()
    link.symlink_to(real)
    assert install.configure("vscode", project).status == install.STATUS_DONE
    assert link.is_symlink()
    assert "fachwerk" in real.read_text(encoding="utf-8")


OPENCODE_ENTRY = {"type": "local", "command": ["uvx", "fachwerk-mcp", "stdio"]}


def opencode_file(project: Path, text: str, name: str = "opencode.jsonc") -> Path:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_opencode_a_differing_entry_is_reported_on_the_first_run(
    project: Path,
) -> None:
    text = '{"mcp":{"servers":{"fachwerk":{"type":"local","command":["x"]}}}}'
    path = opencode_file(project, text)
    assert install.configure("opencode", project).status == install.STATUS_DIFFERS
    assert path.read_text(encoding="utf-8") == text
    assert install.connection("opencode", project)[0] == install.DIFFERENT
    assert (
        install.configure("opencode", project, force=True).status == install.STATUS_DONE
    )
    assert install.connection("opencode", project)[0] == install.CONNECTED


@pytest.mark.parametrize(
    "text",
    ['{"mcp": []}', '{"mcp":{"servers":"x"}}', '{"mcp":{"servers":{"fachwerk":5}}}'],
)
def test_opencode_a_value_that_is_no_table_is_never_called_configured(
    project: Path, text: str
) -> None:
    path = opencode_file(project, text)
    outcome = install.configure("opencode", project)
    assert outcome.status in (install.STATUS_MANUAL, install.STATUS_DIFFERS)
    assert path.read_text(encoding="utf-8") == text


def test_opencode_only_the_entry_counts_not_the_schema(project: Path) -> None:
    entry = {"mcp": {"servers": {"fachwerk": OPENCODE_ENTRY}}}
    for extra in ({}, {"$schema": "https://example.com/old.json"}):
        text = json.dumps({**extra, **entry})
        path = opencode_file(project, text)
        assert install.configure("opencode", project).status == install.STATUS_PRESENT
        assert install.connection("opencode", project)[0] == install.CONNECTED
        assert path.read_text(encoding="utf-8") == text


def test_opencode_comments_and_trailing_commas_are_read_but_not_edited(
    project: Path,
) -> None:
    entry = json.dumps({"mcp": {"servers": {"fachwerk": OPENCODE_ENTRY}}})[:-1]
    path = opencode_file(project, f"// mine\n{entry},}}\n")
    assert install.connection("opencode", project)[0] == install.CONNECTED
    assert install.configure("opencode", project).status == install.STATUS_PRESENT
    other = opencode_file(project, '// mine\n{"model": "x",}\n')
    outcome = install.configure("opencode", project)
    assert outcome.status == install.STATUS_MANUAL
    assert "trailing commas" in outcome.text
    assert other.read_text(encoding="utf-8").startswith("// mine")
    assert path == other


def test_opencode_a_byte_order_mark_is_skipped_and_text_is_kept_as_written(
    project: Path,
) -> None:
    path = project / "opencode.jsonc"
    path.write_bytes(('﻿{"instructions": "café"}').encode())
    assert install.configure("opencode", project).status == install.STATUS_DONE
    text = path.read_text(encoding="utf-8")
    assert "café" in text
    assert "fachwerk" in text


def test_opencode_the_older_flat_entry_is_the_one_that_counts(project: Path) -> None:
    flat = {"mcp": {"fachwerk": {**OPENCODE_ENTRY, "enabled": True}}}
    path = opencode_file(project, json.dumps(flat))
    assert install.configure("opencode", project).status == install.STATUS_PRESENT
    stale = {"mcp": {"fachwerk": {"type": "local", "command": ["old"]}}}
    path.write_text(json.dumps(stale), encoding="utf-8")
    assert install.configure("opencode", project).status == install.STATUS_DIFFERS
    assert (
        install.configure("opencode", project, force=True).status == install.STATUS_DONE
    )
    assert json.loads(path.read_text(encoding="utf-8"))["mcp"]["fachwerk"][
        "command"
    ] == [
        "uvx",
        "fachwerk-mcp",
        "stdio",
    ]
    assert "servers" not in json.loads(path.read_text(encoding="utf-8"))["mcp"]


def test_opencode_an_entry_in_another_file_it_reads_is_found(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = json.dumps({"mcp": {"servers": {"fachwerk": OPENCODE_ENTRY}}})
    opencode_file(project, entry, ".opencode/opencode.jsonc")
    assert install.configure("opencode", project).status == install.STATUS_PRESENT
    assert not (project / "opencode.jsonc").exists()
    (project / ".opencode" / "opencode.jsonc").unlink()
    config = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    assert install.how_found("opencode") == ""
    (config / "opencode").mkdir(parents=True)
    assert install.how_found("opencode") == f"folder {config / 'opencode'}"
    (config / "opencode" / "opencode.jsonc").write_text(entry, encoding="utf-8")
    assert install.connection("opencode", project)[0] == install.CONNECTED
    assert install.configure("opencode", project).status == install.STATUS_PRESENT


def test_a_file_that_cannot_be_written_is_not_replaced(project: Path) -> None:
    path = opencode_file(project, '{"model": "x"}')
    path.chmod(0o444)
    outcome = install.configure("opencode", project)
    assert outcome.status == install.STATUS_FAILED
    assert "add this to it yourself" in outcome.text
    assert path.read_text(encoding="utf-8") == '{"model": "x"}'


CONNECTED_OUTPUT = (
    "fachwerk:\n  Scope: Local config (private to you in this project)\n"
    "  Status: ✔ Connected\n  Type: stdio\n"
)
FAILED_OUTPUT = (
    "fachwerk:\n  Scope: Local config (private to you in this project)\n"
    "  Status: ✘ Failed to connect\n"
    "  Issue: ENOENT: no such file or directory, posix_spawn '/nonexistent/prog'\n"
)
PENDING_OUTPUT = (
    "fachwerk:\n  Scope: Project config (shared via .mcp.json)\n"
    "  Status: ⏸ Pending approval (run `claude` to approve)\n"
)


def claude_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output: str, *, code: int = 0
) -> Path:
    """Put a `claude` on the PATH whose `mcp get` prints `output`; return the file that records every call."""
    folder = tmp_path / "bin"
    folder.mkdir()
    record = tmp_path / "claude.log"
    text = tmp_path / "claude.out"
    text.write_text(output, encoding="utf-8")
    script = folder / "claude"
    script.write_text(
        f'#!/bin/sh\necho "$@" >> {record}\n'
        f'case "$2" in get) cat {text}; exit {code} ;; esac\nexit 0\n',
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    return record


def test_claude_code_a_connected_entry_is_present(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = claude_says(tmp_path, monkeypatch, CONNECTED_OUTPUT)
    assert install.connection("claude-code", project)[0] == install.CONNECTED
    assert install.configure("claude-code", project).status == install.STATUS_PRESENT
    assert "add-json" not in record.read_text(encoding="utf-8")


def test_claude_code_an_entry_that_does_not_connect_is_not_called_configured(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = claude_says(tmp_path, monkeypatch, FAILED_OUTPUT)
    state, detail = install.connection("claude-code", project)
    assert state == install.FAILING
    assert "Failed to connect: ENOENT" in detail
    outcome = install.configure("claude-code", project)
    assert outcome.status == install.STATUS_DIFFERS
    assert "does not connect" in outcome.text
    assert "add-json" not in record.read_text(encoding="utf-8")
    forced = install.configure("claude-code", project, force=True)
    assert forced.status == install.STATUS_DONE
    calls = record.read_text(encoding="utf-8")
    assert "mcp remove fachwerk" in calls
    assert "mcp add-json" in calls


def test_claude_code_an_entry_that_waits_for_approval_is_not_replaced(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_says(tmp_path, monkeypatch, PENDING_OUTPUT)
    assert install.connection("claude-code", project)[0] == install.UNKNOWN
    outcome = install.configure("claude-code", project)
    assert outcome.status == install.STATUS_PRESENT
    assert "Pending approval" in outcome.text


def test_claude_code_no_entry_and_no_answer_in_time_are_told_apart(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_says(tmp_path, monkeypatch, "No MCP server named fachwerk\n", code=1)
    assert install.connection("claude-code", project)[0] == install.NOT_CONNECTED
    folder = tmp_path / "slow"
    folder.mkdir()
    script = folder / "claude"
    script.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    monkeypatch.setattr(install, "SECONDS", 0.3)
    state, detail = install.connection("claude-code", project)
    assert state == install.UNKNOWN
    assert "no answer within" in detail
