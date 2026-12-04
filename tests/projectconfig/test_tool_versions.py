# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The recorded version of the checking tool: the record, the warning once per session, accepting on the command line, and that the model cannot accept."""

from __future__ import annotations

import io
import stat
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.projectconfig import commands, keys, service, tool_versions
from fachwerk_mcp.storage.audit import AuditLog

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs

OLD = {"ruff": "0.17.1"}
NEW = {"ruff": "0.17.6"}


@pytest.fixture
def versions(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Let the gate run with the versions of this table (a test changes it to simulate an update)."""
    table = dict(OLD)
    monkeypatch.setattr(tool_versions, "current", lambda: dict(table))
    return table


def test_compare_names_each_changed_entry() -> None:
    found = tool_versions.compare(
        {"ruff": "0.17.1", "other": "1.9.4"},
        {"ruff": "0.17.6", "third": "3.14"},
    )
    assert [d.line() for d in found] == [
        "- other: 1.9.4 -> (none)",
        "- ruff: 0.17.1 -> 0.17.6",
        "- third: (none) -> 3.14",
    ]


def test_the_record_lives_in_the_state_folder_readable_by_the_user_alone(
    dirs: Dirs, project: Path, versions: dict[str, str]
) -> None:
    done, changed = tool_versions.record(
        dirs, project, tool_versions.FIRST_USE, by="server", via="first call"
    )
    path = dirs.tool_versions_file(project)
    assert path.is_relative_to(dirs.state)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert changed == []
    found = tool_versions.read(dirs, project)
    assert found is not None
    assert found.versions == versions
    assert found.recorded == done.recorded
    assert found.reason == tool_versions.FIRST_USE
    assert not list(project.rglob("tool-versions.json"))


def test_the_first_call_records_and_a_change_is_warned_once_per_session(
    dirs: Dirs, project: Path, versions: dict[str, str]
) -> None:
    session = tool_versions.SessionWarnings(dirs)
    assert session.pending(project, "default") == ""
    assert tool_versions.read(dirs, project) is not None
    versions.update(NEW)
    # the comparison of a session is made once: the same session saw the old versions
    assert session.pending(project, "default") == ""
    later = tool_versions.SessionWarnings(dirs)
    text = later.pending(project, "default")
    assert "WARNING" in text
    assert "- ruff: 0.17.1 -> 0.17.6" in text
    assert "can get another verdict" in text
    assert f"fachwerk-mcp gate accept-versions --project {project}" in text
    # not delivered yet (a refused call): it stays
    assert later.pending(project, "default") == text
    later.shown(project, "default")
    assert later.pending(project, "default") == ""
    # another caller of the same server gets it once too
    assert "WARNING" in later.pending(project, "other")


def test_accepting_on_the_command_line_records_audits_and_ends_the_warning(
    dirs: Dirs, project: Path, versions: dict[str, str]
) -> None:
    tool_versions.SessionWarnings(dirs).pending(project, "default")
    versions.update(NEW)
    session = tool_versions.SessionWarnings(dirs)
    assert "WARNING" in session.pending(project, "default")
    out = io.StringIO()
    assert commands.gate_versions(dirs, project, out) == commands.OK
    assert "DIFFERENT now" in out.getvalue()
    assert "- ruff: 0.17.1 -> 0.17.6" in out.getvalue()
    assert "What this means" in out.getvalue()
    out = io.StringIO()
    assert commands.gate_accept_versions(dirs, project, out) == commands.OK
    assert "accepted: ruff: 0.17.1 -> 0.17.6" in out.getvalue()
    # a warning that was made but not delivered is dropped, also in the running session
    assert session.pending(project, "default") == ""
    assert tool_versions.SessionWarnings(dirs).pending(project, "default") == ""
    events = [
        e
        for e in AuditLog(dirs.audit_file).read()
        if e["event"].startswith("gate.versions")
    ]
    assert [e["event"] for e in events] == [
        "gate.versions_recorded",
        "gate.versions_accepted",
    ]
    assert events[-1]["old"]["ruff"] == "0.17.1"
    assert events[-1]["versions"]["ruff"] == "0.17.6"
    assert events[-1]["via"] == service.CLI
    out = io.StringIO()
    commands.gate_versions(dirs, project, out)
    assert "the gate runs with them" in out.getvalue()


@pytest.mark.parametrize(
    "changes",
    [
        {"tool_versions": {"ruff": "0.17.6"}},
        {"code_gate": {"versions": {"ruff": "0.17.6"}}},
    ],
)
def test_the_model_cannot_propose_to_accept_versions(
    project: Path, changes: dict[str, object]
) -> None:
    checked = keys.check(changes, project)
    assert not checked.values
    assert len(checked.problems) == 1
    assert "accepted by the user alone" in checked.problems[0]
    assert "gate accept-versions" in checked.problems[0]


def test_the_current_versions_are_the_ruff_of_the_server() -> None:
    found = tool_versions.current()
    assert list(found) == ["ruff"]
    assert found["ruff"][0].isdigit()
