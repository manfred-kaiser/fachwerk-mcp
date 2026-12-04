# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The command line (`config`, `gate`)."""

from __future__ import annotations

import io
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp import cli
from fachwerk_mcp.code import light
from fachwerk_mcp.projectconfig import service, store

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


@pytest.fixture
def config(dirs: Dirs) -> service.ConfigService:
    return service.ConfigService(dirs)


# -- the command line ---------------------------------------------------------------------------------------


def run(dirs: Dirs, monkeypatch: pytest.MonkeyPatch, *argv: str) -> tuple[int, str]:
    """Run `fachwerk-mcp` with the arguments in the XDG folders of the test; return the exit status and what it printed."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(dirs.config.parent))
    monkeypatch.setenv("XDG_STATE_HOME", str(dirs.state.parent))
    monkeypatch.setenv("XDG_CACHE_HOME", str(dirs.cache.parent))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", out)
    return cli.main(list(argv)), out.getvalue()


def test_config_list_shows_what_waits_and_nothing_else(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status, text = run(dirs, monkeypatch, "config", "list")
    assert status == 0
    assert "No proposals wait for you." in text
    waiting = config.propose(
        project,
        {"ignore": ["gen/"]},
        "tighter",
        "assistant",
    ).proposal
    done = config.propose(project, {"ignore": ["x/"]}, "", "assistant").proposal
    assert waiting is not None
    assert done is not None
    config.reject(done.id, "u", "cli")
    _, text = run(dirs, monkeypatch, "config", "list")
    assert waiting.id in text
    assert done.id not in text
    assert "reason: tighter" in text
    assert str(project) in text
    _, everything = run(dirs, monkeypatch, "config", "list", "--all")
    assert done.id in everything


def test_config_approve_asks_and_applies_on_yes(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proposal = config.propose(project, {"ignore": ["build/"]}, "", "assistant").proposal
    assert proposal is not None
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    status, text = run(dirs, monkeypatch, "config", "approve", proposal.id)
    assert status != 0
    assert "Not applied" in text
    assert config.log.get(proposal.id).status == "pending"
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    status, text = run(dirs, monkeypatch, "config", "approve", proposal.id)
    assert status == 0
    assert "applied: ignore" in text
    decided = config.log.get(proposal.id)
    assert (decided.status, decided.via) == ("approved", "cli")
    assert store.SettingsFile(dirs.project_config(project)).get(("ignore",)) == [
        "build/"
    ]


def test_config_approve_without_a_keyboard_needs_yes(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proposal = config.propose(
        project,
        {"ignore": ["gen/"]},
        "",
        "assistant",
    ).proposal
    assert proposal is not None
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    status, text = run(dirs, monkeypatch, "config", "approve", proposal.id)
    assert status == 2
    assert "--yes" in text
    assert not dirs.project_config(project).exists()
    status, _ = run(dirs, monkeypatch, "config", "approve", proposal.id, "--yes")
    assert status == 0


def test_config_reject_and_show_and_unknown_ids(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proposal = config.propose(
        project,
        {"ignore": ["gen/"]},
        "r",
        "assistant",
    ).proposal
    assert proposal is not None
    status, text = run(dirs, monkeypatch, "config", "show", proposal.id[:4])
    assert status == 0
    assert "proposed by assistant" in text
    status, _ = run(dirs, monkeypatch, "config", "reject", proposal.id)
    assert status == 0
    assert config.log.get(proposal.id).status == "rejected"
    status, text = run(dirs, monkeypatch, "config", "reject", proposal.id)
    assert status == 1
    assert "already rejected" in text
    status, text = run(dirs, monkeypatch, "config", "approve", "nothing", "--yes")
    assert status == 1
    assert "no proposal" in text


def test_gate_show_names_the_profile_the_rules_the_target_and_the_limits(
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (project / "pyproject.toml").write_text(
        '[project]\nname = "x"\nrequires-python = ">=3.10"\n', encoding="utf-8"
    )
    status, text = run(dirs, monkeypatch, "gate", "show", "--project", str(project))
    assert status == 0
    assert "Profile: light (the only profile)" in text
    assert light.UNIVERSAL_RULES in text
    assert light.SECURITY_RULES in text
    assert "target version Python 3.10 (requires-python)" in text
    assert "not checked: format" in text


def test_gate_show_names_a_former_profile_and_a_removed_setting(
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dirs.config_file.parent.mkdir(parents=True, exist_ok=True)
    dirs.config_file.write_text(
        '[code_gate]\nprofile = "recommended"\nmode = "strict"\n', encoding="utf-8"
    )
    status, text = run(dirs, monkeypatch, "gate", "show", "--project", str(project))
    assert status == 0
    assert "Problem: code_gate.profile = 'recommended': not available" in text
    assert "Problem: code_gate.mode: this setting does not exist any more" in text


def test_gate_set_no_longer_exists(
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(SystemExit):
        run(dirs, monkeypatch, "gate", "set", "recommended", "--project", str(project))


def test_gate_show_of_a_missing_folder_is_refused(
    dirs: Dirs,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    status, text = run(
        dirs, monkeypatch, "gate", "show", "--project", str(tmp_path / "none")
    )
    assert status == 2
    assert "is not a folder" in text
