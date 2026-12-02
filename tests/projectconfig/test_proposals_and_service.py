# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Proposals and the service: recorded, decided by the user, written to the settings file and the audit log."""

from __future__ import annotations

import datetime as dt
import stat
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.projectconfig import proposals, service, store

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


def make_clock() -> Callable[[], dt.datetime]:
    """Return a clock that moves one minute with every look."""
    moment = [dt.datetime(2026, 12, 2, 8, 0, tzinfo=dt.UTC)]

    def clock() -> dt.datetime:
        moment[0] += dt.timedelta(minutes=1)
        return moment[0]

    return clock


@pytest.fixture
def config(dirs: Dirs) -> service.ConfigService:
    return service.ConfigService(dirs, clock=make_clock())


def test_a_proposal_is_recorded_as_pending_and_applies_nothing(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
) -> None:
    found = config.propose(project, {"gate_mode": "strict"}, "tighter", "assistant")
    assert found.proposal is not None
    assert found.proposal.status == proposals.PENDING
    assert not dirs.project_config(project).exists()
    assert stat.S_IMODE(dirs.proposals_file.stat().st_mode) == 0o600


def test_the_same_pending_proposal_is_not_recorded_twice(
    config: service.ConfigService,
    project: Path,
) -> None:
    first = config.propose(project, {"gate_mode": "strict"}, "a", "x").proposal
    second = config.propose(project, {"gate_mode": "strict"}, "b", "x").proposal
    assert first is not None
    assert second is not None
    assert first.id == second.id
    assert len(config.log.all()) == 1


def test_a_refused_proposal_is_not_recorded_but_audited(
    config: service.ConfigService,
    project: Path,
) -> None:
    found = config.propose(
        project,
        {"code_gate": {"profile": "project"}},
        "weaker",
        "assistant",
    )
    assert found.proposal is None
    assert "only be set by the user" in found.problems[0]
    assert not config.log.all()
    (event,) = config.audit.read()
    assert event["event"] == "config.refused"
    assert event["proposed_by"] == "assistant"


def test_approving_writes_the_settings_and_the_audit_log(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
) -> None:
    proposal = config.propose(
        project,
        {"gate_mode": "strict", "ignore": ["gen/"]},
        "why",
        "assistant",
    ).proposal
    assert proposal is not None
    done = config.approve(proposal.id, "alice", service.CLI)
    assert {c.key for c in done} == {"gate_mode", "ignore"}
    file = store.SettingsFile(dirs.project_config(project))
    assert file.get(("code_gate", "mode")) == "strict"
    assert file.get(("ignore",)) == ["gen/"]
    decided = config.log.get(proposal.id)
    assert (decided.status, decided.decided_by, decided.via) == (
        "approved",
        "alice",
        "cli",
    )
    events = [e for e in config.audit.read() if e["event"] == "config.changed"]
    assert {e["key"] for e in events} == {"gate_mode", "ignore"}
    mode = next(e for e in events if e["key"] == "gate_mode")
    assert mode["old"] is None
    assert mode["new"] == "strict"
    assert mode["proposed_by"] == "assistant"
    assert mode["confirmed_by"] == "alice"
    assert mode["via"] == "cli"
    assert mode["t"].startswith("2026-12-02T08:")


def test_a_second_approval_and_an_approval_of_a_rejected_proposal_fail(
    config: service.ConfigService,
    project: Path,
) -> None:
    one = config.propose(project, {"gate_mode": "strict"}, "", "x").proposal
    two = config.propose(project, {"gate_mode": "off"}, "", "x").proposal
    assert one is not None
    assert two is not None
    config.approve(one.id, "u", service.CLI)
    with pytest.raises(service.ConfigError, match="already approved"):
        config.approve(one.id, "u", service.CLI)
    config.reject(two.id, "u", service.CLI)
    with pytest.raises(service.ConfigError, match="already rejected"):
        config.approve(two.id, "u", service.CLI)


def test_the_values_are_checked_again_when_approving(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
) -> None:
    (project / "lib").mkdir()
    proposal = config.propose(project, {"source_roots": ["lib"]}, "", "x").proposal
    assert proposal is not None
    (project / "lib").rmdir()
    with pytest.raises(service.ConfigError, match="no longer valid"):
        config.approve(proposal.id, "u", service.CLI)
    assert not dirs.project_config(project).exists()
    assert config.log.get(proposal.id).status == proposals.PENDING


def test_a_rejected_proposal_is_not_asked_again_in_this_session(
    dirs: Dirs,
    project: Path,
) -> None:
    session = service.ConfigService(dirs, clock=make_clock())
    proposal = session.propose(project, {"gate_mode": "off"}, "", "x").proposal
    assert proposal is not None
    session.reject(proposal.id, "u", service.CLI)
    again = session.propose(project, {"gate_mode": "off"}, "", "x")
    assert again.proposal is None
    assert "declined" in again.note
    # a different proposal is not blocked
    assert session.propose(project, {"gate_mode": "strict"}, "", "x").proposal
    # a later session may ask again
    later = service.ConfigService(
        dirs,
        clock=lambda: dt.datetime(2027, 1, 1, tzinfo=dt.UTC),
    )
    assert later.propose(project, {"gate_mode": "off"}, "", "x").proposal is not None


def test_a_proposal_that_changes_nothing_is_not_recorded(
    config: service.ConfigService,
    project: Path,
) -> None:
    first = config.propose(project, {"ignore": ["a/"]}, "", "x").proposal
    assert first is not None
    config.approve(first.id, "u", service.CLI)
    same = config.propose(project, {"ignore": ["a/"]}, "", "x")
    assert same.proposal is None
    assert "already" in same.note


def test_a_change_can_be_cleared_again(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
) -> None:
    first = config.propose(project, {"ignore": ["a/"]}, "", "x").proposal
    assert first is not None
    config.approve(first.id, "u", service.CLI)
    clear = config.propose(project, {"ignore": None}, "", "x").proposal
    assert clear is not None
    (change,) = config.approve(clear.id, "u", service.CLI)
    assert (change.old, change.new) == (["a/"], None)
    assert "cleared" in change.line()
    assert store.SettingsFile(dirs.project_config(project)).read() == {}


def test_an_id_can_be_given_by_its_start_and_a_wrong_one_is_an_error(
    config: service.ConfigService,
    project: Path,
) -> None:
    proposal = config.propose(project, {"gate_mode": "strict"}, "", "x").proposal
    assert proposal is not None
    assert config.log.get(proposal.id[:3]).id == proposal.id
    with pytest.raises(proposals.ProposalError):
        config.log.get("zzzz")
    with pytest.raises(proposals.ProposalError):
        config.log.get("")


def test_status_lists_pending_first_and_only_the_project(
    config: service.ConfigService,
    project: Path,
    tmp_path: Path,
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    config.propose(other, {"gate_mode": "off"}, "", "x")
    a = config.propose(project, {"gate_mode": "strict"}, "", "x").proposal
    b = config.propose(project, {"ignore": ["z/"]}, "", "x").proposal
    assert a is not None
    assert b is not None
    config.approve(a.id, "u", service.CLI)
    lines = config.status_text(project).splitlines()
    assert [line.split()[1] for line in lines] == ["pending", "approved"]
    assert config.pending_count(project) == 1
    assert config.status_text(tmp_path / "nothing") == "No proposals for this project."


def test_a_damaged_line_of_the_log_is_left_out(
    config: service.ConfigService,
    dirs: Dirs,
    project: Path,
) -> None:
    config.propose(project, {"gate_mode": "strict"}, "", "x")
    with dirs.proposals_file.open("a") as stream:
        stream.write("not json\n{}\n")
    assert len(config.log.all()) == 1


def test_the_question_shows_old_and_new_value_the_reason_and_warnings(
    config: service.ConfigService,
    project: Path,
) -> None:
    checked = config.check(
        project,
        {"gate_mode": "off", "test_command": "pytest -x", "language_server": False},
    )
    text = config.question(project, checked, "the tests are slow")
    assert 'settings of "demo"' in text
    assert "gate_mode: normal (default) -> off" in text
    assert "Reason: the tests are slow" in text
    assert "only syntax and structure" in text
    assert "`pytest -x`" in text
    assert "language server" in text
    assert "outside the project" in text


def test_an_interpreter_inside_the_project_is_flagged(
    config: service.ConfigService,
    project: Path,
) -> None:
    python = project / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n")
    python.chmod(0o755)
    checked = config.check(project, {"python": str(python)})
    assert "lies in the project folder" in config.question(project, checked, "r")
