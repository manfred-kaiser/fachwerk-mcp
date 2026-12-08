# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`fachwerk-mcp remove` takes back the entry init wrote, and only that."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from fachwerk_mcp import cli
from fachwerk_mcp.cli import main
from fachwerk_mcp.clients import install, remove, wrapup
from fachwerk_mcp.storage.dirs import Dirs
from tests.clients.test_install import claude_says


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    return folder


@pytest.fixture
def codex_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "codex"
    folder.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(folder))
    return folder


@pytest.mark.parametrize("client", ["cursor", "vscode", "opencode"])
def test_a_file_that_held_only_the_entry_goes(project: Path, client: str) -> None:
    assert install.configure(client, project).status == install.STATUS_DONE
    outcome = install.unconfigure(client, project)
    assert outcome.status == install.STATUS_REMOVED
    assert install.connection(client, project)[0] == install.NOT_CONNECTED
    assert not [path for path in project.rglob("*") if path.is_file()]
    assert install.unconfigure(client, project).status == install.STATUS_ABSENT


def test_the_rest_of_a_file_stays(project: Path) -> None:
    path = project / "opencode.jsonc"
    path.write_text(
        json.dumps({"model": "mine", "mcp": {"servers": {"other": {"type": "local"}}}}),
        encoding="utf-8",
    )
    install.configure("opencode", project)
    assert install.unconfigure("opencode", project).status == install.STATUS_REMOVED
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "model": "mine",
        "mcp": {"servers": {"other": {"type": "local"}}},
        "$schema": "https://opencode.ai/config.json",
    }


def test_a_dry_run_changes_nothing(project: Path) -> None:
    install.configure("cursor", project)
    before = (project / ".cursor" / "mcp.json").read_text(encoding="utf-8")
    outcome = install.unconfigure("cursor", project, dry_run=True)
    assert outcome.status == install.STATUS_WOULD_REMOVE
    assert (project / ".cursor" / "mcp.json").read_text(encoding="utf-8") == before


def test_an_entry_that_is_not_the_one_init_writes_needs_force(project: Path) -> None:
    path = project / ".cursor" / "mcp.json"
    path.parent.mkdir()
    text = json.dumps({"mcpServers": {"fachwerk": {"command": "mine"}}})
    path.write_text(text, encoding="utf-8")
    assert install.unconfigure("cursor", project).status == install.STATUS_DIFFERS
    assert path.read_text(encoding="utf-8") == text
    forced = install.unconfigure("cursor", project, force=True)
    assert forced.status == install.STATUS_REMOVED
    assert not path.exists()


def test_a_file_with_comments_is_not_edited(project: Path) -> None:
    install.configure("opencode", project)
    path = project / "opencode.jsonc"
    text = "// mine\n" + path.read_text(encoding="utf-8")
    path.write_text(text, encoding="utf-8")
    outcome = install.unconfigure("opencode", project)
    assert outcome.status == install.STATUS_MANUAL
    assert "mcp.servers.fachwerk" in outcome.text
    assert path.read_text(encoding="utf-8") == text


def test_the_older_flat_entry_of_opencode_is_taken_out_too(project: Path) -> None:
    path = project / "opencode.jsonc"
    flat = {"type": "local", "command": ["uvx", "fachwerk-mcp", "stdio"]}
    path.write_text(
        json.dumps({"mcp": {"fachwerk": flat}, "model": "x"}), encoding="utf-8"
    )
    assert install.unconfigure("opencode", project).status == install.STATUS_REMOVED
    assert json.loads(path.read_text(encoding="utf-8")) == {"model": "x"}


def test_codex_gets_its_table_back_out(project: Path, codex_home: Path) -> None:
    config = codex_home / "config.toml"
    config.write_text('model = "x"\n\n[tui]\nnotify = true\n', encoding="utf-8")
    before = config.read_text(encoding="utf-8")
    assert install.configure("codex", project).status == install.STATUS_DONE
    assert (
        install.unconfigure("codex", project, dry_run=True).status
        == install.STATUS_WOULD_REMOVE
    )
    assert install.unconfigure("codex", project).status == install.STATUS_REMOVED
    assert config.read_text(encoding="utf-8") == before
    assert install.connection("codex", project)[0] == install.NOT_CONNECTED
    assert install.unconfigure("codex", project).status == install.STATUS_ABSENT


def test_codex_a_table_in_the_middle_and_its_sub_tables_go(
    project: Path, codex_home: Path
) -> None:
    config = codex_home / "config.toml"
    config.write_text(
        'model = "x"\n\n[mcp_servers.fachwerk]\ncommand = "uvx"\nargs = ["fachwerk-mcp", "stdio"]\n\n'
        '[mcp_servers.fachwerk.env]\nA = "1"\n\n[mcp_servers.other]\ncommand = "o"\n',
        encoding="utf-8",
    )
    outcome = install.unconfigure("codex", project, force=True)
    assert outcome.status == install.STATUS_REMOVED
    assert config.read_text(encoding="utf-8") == (
        'model = "x"\n\n[mcp_servers.other]\ncommand = "o"\n'
    )


def test_codex_a_definition_that_cannot_be_cut_out_is_left(
    project: Path, codex_home: Path
) -> None:
    config = codex_home / "config.toml"
    text = '[mcp_servers]\nfachwerk = { command = "uvx", args = ["fachwerk-mcp", "stdio"] }\n'
    config.write_text(text, encoding="utf-8")
    outcome = install.unconfigure("codex", project, force=True)
    assert outcome.status == install.STATUS_MANUAL
    assert config.read_text(encoding="utf-8") == text


def test_claude_code_is_asked_to_remove_the_entry(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    record = tmp_path / "claude.log"
    script = folder / "claude"
    script.write_text(f'#!/bin/sh\necho "$@" >> {record}\nexit 0\n', encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    outcome = install.unconfigure("claude-code", project)
    assert outcome.status == install.STATUS_REMOVED
    assert "mcp remove fachwerk -s local" in record.read_text(encoding="utf-8")
    install.unconfigure("claude-code", project, user=True)
    assert "mcp remove fachwerk -s user" in record.read_text(encoding="utf-8")


def test_claude_code_without_the_program_is_a_step_by_hand(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/nonexistent")
    outcome = install.unconfigure("claude-code", project)
    assert outcome.status == install.STATUS_MANUAL
    assert "claude mcp remove fachwerk -s local" in outcome.text


def test_the_remembered_python_is_forgotten(project: Path) -> None:
    dirs = Dirs.from_environment(os.environ)
    absent = remove.forget_python(dirs, project, dry_run=False)
    assert absent.status == install.STATUS_ABSENT
    worked, _ = wrapup.remember_python(
        dirs, project, Path(sys.executable), dry_run=False
    )
    assert worked
    assert remove.remembered_python(dirs, project)
    would = remove.forget_python(dirs, project, dry_run=True)
    assert would.status == install.STATUS_WOULD_REMOVE
    assert remove.remembered_python(dirs, project)
    done = remove.forget_python(dirs, project, dry_run=False)
    assert done.status == install.STATUS_REMOVED
    assert not remove.remembered_python(dirs, project)
    assert not dirs.project_config(project).exists()


def test_the_command_takes_out_what_is_named(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    install.configure("cursor", project)
    install.configure("opencode", project)
    assert main(["remove", "cursor", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "cursor: removed" in out
    assert "Start the clients again" in out
    assert install.connection("cursor", project)[0] == install.NOT_CONNECTED
    assert install.connection("opencode", project)[0] == install.CONNECTED


def test_the_command_with_all_takes_out_every_entry_and_the_python(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    install.configure("cursor", project)
    install.configure("opencode", project)
    assert main(["init", "--python", sys.executable, "--project", str(project)]) == 0
    capsys.readouterr()
    assert main(["remove", "--all", "--json", "--project", str(project)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert sorted(data["removed"]) == ["cursor", "opencode", "python"]
    assert [path.name for path in project.rglob("*") if path.is_file()] == ["app.py"]


def test_the_command_refuses_to_guess_without_a_terminal(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    install.configure("cursor", project)
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: False)
    assert main(["remove", "--project", str(project)]) == 2
    assert "name what to remove" in capsys.readouterr().err
    assert main(["remove", "nonsense", "--project", str(project)]) == 2
    assert main(["remove", "cursor", "--all", "--project", str(project)]) == 2
    assert install.connection("cursor", project)[0] == install.CONNECTED


def test_the_command_asks_for_each_entry_on_a_terminal(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    install.configure("cursor", project)
    install.configure("opencode", project)
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    questions: list[str] = []

    def answer(question: str) -> str:
        questions.append(question)
        return "y" if "opencode" in question else "n"

    monkeypatch.setattr("builtins.input", answer)
    assert main(["remove", "--project", str(project)]) == 0
    assert len(questions) == 2
    assert install.connection("cursor", project)[0] == install.CONNECTED
    assert install.connection("opencode", project)[0] == install.NOT_CONNECTED
    assert "opencode: removed" in capsys.readouterr().out


FOREIGN_OUTPUT = (
    "fachwerk:\n  Scope: Local config (private to you in this project)\n"
    "  Status: ✔ Connected\n  Type: stdio\n  Command: node\n  Args: server.js\n"
)


def test_claude_code_an_entry_that_starts_another_program_is_not_ours(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry named fachwerk that starts `node` is neither taken for ours by `init` nor removed without `--force`."""
    record = claude_says(tmp_path, monkeypatch, FOREIGN_OUTPUT)
    assert install.connection("claude-code", project)[0] == install.DIFFERENT
    assert install.configure("claude-code", project).status == install.STATUS_DIFFERS
    outcome = install.unconfigure("claude-code", project)
    assert outcome.status == install.STATUS_DIFFERS
    assert "mcp remove" not in record.read_text(encoding="utf-8")
    forced = install.unconfigure("claude-code", project, force=True)
    assert forced.status == install.STATUS_REMOVED
    assert "mcp remove fachwerk -s local" in record.read_text(encoding="utf-8")


def test_claude_code_our_own_entry_is_removed_without_force(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry that starts `uvx fachwerk-mcp stdio` is the one `init` writes."""
    ours = FOREIGN_OUTPUT.replace("node", "uvx").replace(
        "server.js", "fachwerk-mcp stdio"
    )
    claude_says(tmp_path, monkeypatch, ours)
    assert install.connection("claude-code", project)[0] == install.CONNECTED
    assert install.unconfigure("claude-code", project).status == install.STATUS_REMOVED


def test_claude_code_a_failing_get_that_is_not_about_a_missing_entry_is_unknown(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `claude mcp get` that fails for another reason is not taken for 'no entry': `init` does not add one, and `remove` leaves the decision to `claude mcp remove`."""
    record = claude_says(tmp_path, monkeypatch, "boom\n", code=1)
    assert install.connection("claude-code", project)[0] == install.UNKNOWN
    assert install.configure("claude-code", project).status == install.STATUS_PRESENT
    assert "add-json" not in record.read_text(encoding="utf-8")
    assert install.unconfigure("claude-code", project).status == install.STATUS_REMOVED
    assert "mcp remove" in record.read_text(encoding="utf-8")


def test_codex_a_comment_above_the_next_table_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The comment right above another table belongs to that table, not to the one that is taken out."""
    home = tmp_path / "codex"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    (home / "config.toml").write_text(
        "# mine\n"
        '[mcp_servers.fachwerk]\ncommand = "uvx"\nargs = ["fachwerk-mcp", "stdio"]\n'
        '# the other one, keep me\n[mcp_servers.other]\ncommand = "x"\n',
        encoding="utf-8",
    )
    outcome = install.unconfigure("codex", tmp_path)
    assert outcome.status == install.STATUS_REMOVED
    left = (home / "config.toml").read_text(encoding="utf-8")
    assert "# the other one, keep me\n[mcp_servers.other]" in left
    assert "fachwerk" not in left


def test_codex_settings_the_user_added_to_the_table_are_not_deleted_without_force(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout or an `env` table in the entry is the user's: `remove` names it and leaves the file, `--force` takes it out."""
    home = tmp_path / "codex"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    path = home / "config.toml"
    path.write_text(
        '[mcp_servers.fachwerk]\ncommand = "uvx"\nargs = ["fachwerk-mcp", "stdio"]\n'
        "tool_timeout_sec = 90\n",
        encoding="utf-8",
    )
    before = path.read_text(encoding="utf-8")
    outcome = install.unconfigure("codex", tmp_path)
    assert outcome.status == install.STATUS_DIFFERS
    assert "tool_timeout_sec" in outcome.text
    assert path.read_text(encoding="utf-8") == before
    forced = install.unconfigure("codex", tmp_path, force=True)
    assert forced.status == install.STATUS_REMOVED
    assert "fachwerk" not in path.read_text(encoding="utf-8")


def test_claude_code_an_entry_in_another_scope_is_not_taken_out_by_mistake(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry in the user scope is not what `remove` without `--user` would take out: it says so instead of announcing a removal that fails."""
    user_entry = (
        "fachwerk:\n  Scope: User config (available in all your projects)\n"
        "  Status: ✔ Connected\n  Type: stdio\n  Command: uvx\n  Args: fachwerk-mcp stdio\n"
    )
    record = claude_says(tmp_path, monkeypatch, user_entry)
    outcome = install.unconfigure("claude-code", project, dry_run=True)
    assert outcome.status == install.STATUS_ABSENT
    assert "--user" in outcome.text
    assert (
        install.unconfigure("claude-code", project, user=True, dry_run=True).status
        == install.STATUS_WOULD_REMOVE
    )
    assert "mcp remove" not in record.read_text(encoding="utf-8")
