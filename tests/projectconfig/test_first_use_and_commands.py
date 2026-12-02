# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The first-use question text, the stored choice of the profile, and the command line (`config`, `gate`)."""

from __future__ import annotations

import io
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp import cli
from fachwerk_mcp.projectconfig import first_use, service, store

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


@pytest.fixture
def config(dirs: Dirs) -> service.ConfigService:
    return service.ConfigService(dirs)


def facts() -> first_use.Facts:
    return first_use.Facts(
        profile="recommended",
        differences=(
            "bandit skips B404 in your project; the recommended profile does not",
        ),
        unsupported=(("pyright", "pyproject.toml"),),
        existing_findings=26,
        high_severity=("B602 subprocess with shell=True",),
    )


def test_the_question_carries_the_facts_the_notices_and_the_statement() -> None:
    text = first_use.question_text("demo", facts())
    assert 'check "demo"' in text
    assert "26" in text
    assert "B602 subprocess with shell=True" in text
    assert "bandit skips B404" in text
    assert "pyright (pyproject.toml)" in text
    # the content that is fixed
    assert "results can differ" in text
    assert "no longer ensure that our strict rules are all kept" in text
    assert "Only the recommended chain is tested and measured by us" in text
    assert "recommended (default)" in text
    assert "not confirmed by you yet" in text


def test_the_question_of_a_project_without_findings_is_short() -> None:
    text = first_use.question_text("demo", first_use.Facts(), chosen=True)
    assert "Findings of the recommended policy" not in text
    assert "not confirmed" not in text


def test_the_stub_supplies_the_profile_and_nothing_else(project: Path) -> None:
    found = first_use.gather_facts(project, {"profile": "project"})
    assert found.profile == "project"
    assert (found.existing_findings, found.differences) == (0, ())


def test_the_answer_is_stored_as_chosen_plus_the_profile(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
) -> None:
    lines = first_use.choose(config, project, "project", via="elicitation")
    assert lines == ["profile: project"]
    file = store.SettingsFile(dirs.project_config(project))
    assert file.get(("code_gate", "chosen")) is True
    assert file.get(("code_gate", "profile")) == "project"
    (event,) = config.audit.read()
    assert event["event"] == "gate.chosen"
    assert (event["confirmed_by"], event["via"]) == ("user", "elicitation")


def test_a_custom_choice_keeps_the_per_tool_settings_and_a_later_one_drops_them(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
) -> None:
    first_use.choose(
        config,
        project,
        "custom",
        {"bandit": "off", "pylint": "project"},
        via="cli",
    )
    file = store.SettingsFile(dirs.project_config(project))
    assert file.get(("code_gate", "chain")) == {"bandit": "off", "pylint": "project"}
    first_use.choose(config, project, "recommended", via="cli")
    assert file.get(("code_gate", "chain")) is None
    assert file.get(("code_gate", "profile")) == "recommended"


@pytest.mark.parametrize(
    ("profile", "chain", "message"),
    [
        ("lenient", {}, "profile is one of"),
        ("project", {"bandit": "off"}, "belong to the profile custom"),
        ("custom", {"nothing": "off"}, "unknown tool"),
        ("custom", {"bandit": "maybe"}, "one of recommended, project, off"),
    ],
)
def test_a_wrong_choice_is_refused_and_nothing_is_written(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
    profile: str,
    chain: dict[str, str],
    message: str,
) -> None:
    with pytest.raises(first_use.GateChoiceError, match=message):
        first_use.choose(config, project, profile, chain, via="cli")
    assert not dirs.project_config(project).exists()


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
        {"gate_mode": "strict"},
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
    proposal = config.propose(project, {"gate_mode": "off"}, "", "assistant").proposal
    assert proposal is not None
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    status, text = run(dirs, monkeypatch, "config", "approve", proposal.id)
    assert status != 0
    assert "Not applied" in text
    assert "only syntax and structure" in text  # the warnings are shown first
    assert config.log.get(proposal.id).status == "pending"
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    status, text = run(dirs, monkeypatch, "config", "approve", proposal.id)
    assert status == 0
    assert "applied: gate_mode" in text
    decided = config.log.get(proposal.id)
    assert (decided.status, decided.via) == ("approved", "cli")
    assert (
        store.SettingsFile(dirs.project_config(project)).get(("code_gate", "mode"))
        == "off"
    )


def test_config_approve_without_a_keyboard_needs_yes(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proposal = config.propose(
        project,
        {"gate_mode": "strict"},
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
        {"gate_mode": "strict"},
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


def test_gate_show_names_the_profile_where_it_comes_from_and_the_notices(
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status, text = run(dirs, monkeypatch, "gate", "show", "--project", str(project))
    assert status == 0
    assert (
        "Profile: recommended (the default, not confirmed by the user yet; default)"
        in text
    )
    assert "results can differ" in text
    assert "Only the recommended chain is tested" in text


def test_gate_set_stores_the_choice_and_show_reports_it(
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status, text = run(
        dirs,
        monkeypatch,
        "gate",
        "set",
        "custom",
        "--tool",
        "bandit=off",
        "--tool",
        "pylint=project",
        "--project",
        str(project),
    )
    assert status == 0
    assert "bandit: off" in text
    _, shown = run(dirs, monkeypatch, "gate", "show", "--project", str(project))
    assert "Profile: custom (chosen by the user; settings file of the project)" in shown
    assert "  bandit: off" in shown
    assert "  black: project (not named)" in shown
    assert "no longer ensure" in shown


def test_gate_set_refuses_wrong_input(
    dirs: Dirs,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    status, text = run(
        dirs,
        monkeypatch,
        "gate",
        "set",
        "custom",
        "--tool",
        "bandit",
        "--project",
        str(project),
    )
    assert status == 2
    assert "NAME=off|project|recommended" in text
    status, text = run(
        dirs,
        monkeypatch,
        "gate",
        "set",
        "recommended",
        "--tool",
        "bandit=off",
        "--project",
        str(project),
    )
    assert status == 2
    status, text = run(
        dirs,
        monkeypatch,
        "gate",
        "show",
        "--project",
        str(tmp_path / "none"),
    )
    assert status == 2
    assert "is not a folder" in text
    assert not dirs.project_config(project).exists()
