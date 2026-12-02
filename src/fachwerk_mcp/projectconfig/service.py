# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Proposing, approving and rejecting changes of the settings of a project; every step is written to the audit log.

The model proposes (`propose`: only known keys, valid values, nothing is applied). The **user** decides: through the question of the client (`elicitation`) or on the command
line (`cli`). There is deliberately no function here that a tool could call on its own authority: `approve` and `reject` are called by the code that carries the user's
answer (the resolver of `config_propose` and `fachwerk-mcp config`), never from a tool argument.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from fachwerk_mcp.code import env
from fachwerk_mcp.code.project_settings import GATE_MODES
from fachwerk_mcp.projectconfig import effective, keys, proposals, store
from fachwerk_mcp.storage.audit import AuditLog

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from fachwerk_mcp.storage.dirs import Dirs

ELICITATION: Final = "elicitation"
CLI: Final = "cli"
CLEARED: Final = "(cleared, the detected value applies again)"


class ConfigError(ValueError):
    """A change cannot be applied (the text says why)."""


def _now() -> dt.datetime:
    """Return the current time (UTC)."""
    return dt.datetime.now(tz=dt.UTC)


@dataclass(frozen=True)
class Proposed:
    """The result of `propose`: the recorded proposal (`None` when nothing was recorded), what is wrong with it, and a note."""

    proposal: proposals.Proposal | None
    problems: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class Change:
    """One applied change of one key."""

    key: str
    old: keys.Value | None
    new: keys.Value | None

    def line(self) -> str:
        """Return the change as text."""
        new = CLEARED if self.new is None else effective.shown(self.new)
        return f"{self.key}: {effective.shown(self.old)} -> {new}"


class ConfigService:
    """The proposals and the settings files of all projects of one server (or of the command line)."""

    def __init__(
        self,
        dirs: Dirs,
        *,
        clock: Callable[[], dt.datetime] = _now,
    ) -> None:
        """Use the directories; `clock` gives the time of an event (tests pass a fixed one). A rejection counts as `this session` when it is newer than this object."""
        self.dirs = dirs
        self._clock = clock
        self.log = proposals.ProposalLog(dirs.proposals_file, clock=clock)
        self.audit = AuditLog(dirs.audit_file, clock=clock)
        self._started = clock().isoformat(timespec="seconds")

    # -- proposing -------------------------------------------------------------------

    def check(self, root: Path, changes: Mapping[str, Any]) -> keys.Checked:
        """Check a proposal (known keys, valid values) without recording it."""
        return keys.check(changes, root)

    def propose(
        self,
        root: Path,
        changes: Mapping[str, Any],
        reason: str,
        proposed_by: str,
    ) -> Proposed:
        """Record a proposal as pending. Nothing is applied. A proposal with a wrong key or value is not recorded (the refusal is audited)."""
        checked = keys.check(changes, root)
        if checked.problems:
            self.audit.record(
                "config.refused",
                project=str(root),
                proposed_by=proposed_by,
                problems=list(checked.problems),
            )
            return Proposed(None, checked.problems)
        if self.log.rejected_since(str(root), dict(checked.values), self._started):
            return Proposed(
                None,
                note="the user declined this change earlier in this session; it is not asked again",
            )
        if not self.differs(root, checked.values):
            return Proposed(None, note="the settings already have these values")
        proposal = self.log.add(str(root), dict(checked.values), reason, proposed_by)
        self.audit.record(
            "config.proposed",
            project=str(root),
            id=proposal.id,
            proposed_by=proposed_by,
            changes=proposal.changes,
            reason=proposal.reason,
        )
        return Proposed(proposal)

    def askable(self, root: Path, checked: keys.Checked) -> bool:
        """Tell whether a checked proposal is worth asking the user about: it changes something and the user has not declined it in this session."""
        return self.differs(root, checked.values) and not self.log.rejected_since(
            str(root),
            dict(checked.values),
            self._started,
        )

    def differs(self, root: Path, values: Mapping[str, keys.Value | None]) -> bool:
        """Tell whether a change would alter the settings file of the user (a value equal to the one stored is no change)."""
        file = store.SettingsFile(self.dirs.project_config(root))
        try:
            return any(
                file.get(keys.SPECS[name].stored) != value
                for name, value in values.items()
            )
        except store.StoreError:
            return True

    # -- deciding --------------------------------------------------------------------

    def approve(self, ident: str, confirmed_by: str, via: str) -> list[Change]:
        """Apply a pending proposal on the user's word and return what changed.

        The values are checked again (a file can have gone since the proposal). `ConfigError` when they are no longer valid or the settings file cannot be written.
        """
        found = self.log.get(ident)
        if found.status != proposals.PENDING:
            msg = f"proposal {found.id} is already {found.status}"
            raise ConfigError(msg)
        root = Path(found.root)
        checked = keys.check(found.changes, root)
        if checked.problems:
            msg = "the proposal is no longer valid: " + "; ".join(checked.problems)
            raise ConfigError(msg)
        file = store.SettingsFile(self.dirs.project_config(root))
        try:
            old: dict[str, Any] = {
                name: file.get(keys.SPECS[name].stored) for name in checked.values
            }
            file.apply(
                {keys.SPECS[n].stored: value for n, value in checked.values.items()},
            )
        except (store.StoreError, OSError) as error:
            msg = f"the settings were not written: {error}"
            raise ConfigError(msg) from error
        self.log.decide(found.id, proposals.APPROVED, confirmed_by, via)
        changes = [Change(n, old[n], v) for n, v in checked.values.items()]
        for change in changes:
            self.audit.record(
                "config.changed",
                project=found.root,
                id=found.id,
                key=change.key,
                old=change.old,
                new=change.new,
                proposed_by=found.proposed_by,
                confirmed_by=confirmed_by,
                via=via,
            )
        return changes

    def reject(self, ident: str, decided_by: str, via: str) -> proposals.Proposal:
        """Record that the user declined a pending proposal."""
        try:
            found = self.log.decide(ident, proposals.REJECTED, decided_by, via)
        except proposals.ProposalError as error:
            raise ConfigError(str(error)) from error
        self.audit.record(
            "config.rejected",
            project=found.root,
            id=found.id,
            proposed_by=found.proposed_by,
            rejected_by=decided_by,
            via=via,
        )
        return found

    # -- reading ---------------------------------------------------------------------

    def status_text(self, root: Path) -> str:
        """Return the proposals of a project (pending, approved, rejected) as text."""
        found = self.log.listing(str(root))
        if not found:
            return "No proposals for this project."
        lines: list[str] = []
        for status in (proposals.PENDING, proposals.APPROVED, proposals.REJECTED):
            lines.extend(describe(p, long=False) for p in found if p.status == status)
        return "\n".join(lines)

    def pending_count(self, root: Path) -> int:
        """Return how many proposals of a project wait for the user."""
        return sum(
            1 for p in self.log.listing(str(root)) if p.status == proposals.PENDING
        )

    # -- the question to the user ------------------------------------------------------

    def question(self, root: Path, checked: keys.Checked, reason: str) -> str:
        """Return the text of the question shown to the user: each setting with its present value and the new one, the reason, and what to look out for."""
        report = effective.compute(root, self.dirs)
        lines = [f'The assistant proposes to change the settings of "{root.name}":', ""]
        for name, value in checked.values.items():
            present = report.value_of(name)
            old = f"{present.value} ({present.source})" if present else "(none)"
            new = CLEARED if value is None else effective.shown(value)
            lines.append(f"  {name}: {old} -> {new}")
        lines.extend(["", f"Reason: {reason.strip() or '(none given)'}"])
        warnings = warnings_for(root, checked.values)
        if warnings:
            lines.append("")
            lines.extend(warnings)
        lines.extend(
            [
                "",
                "The settings are stored outside the project (in your configuration folder). Accept applies them at once; decline keeps everything as it is, and the assistant will not ask again in this conversation.",
            ],
        )
        return "\n".join(lines)


def warnings_for(root: Path, values: Mapping[str, keys.Value | None]) -> list[str]:
    """Return what the user should look at before accepting: an interpreter inside the project, a gate that checks less, a command that is started."""
    out: list[str] = []
    interpreter = values.get("python")
    if isinstance(interpreter, str) and env.PythonEnv(interpreter, "setting").inside(
        root,
    ):
        out.append(
            "Note: this interpreter lies in the project folder and is started for the checks, which is only fine for a project you trust.",
        )
    mode = values.get("gate_mode")
    if isinstance(mode, str) and mode in GATE_MODES and mode != "strict":
        out.append(
            f"Note: gate mode {mode} makes the write gate check "
            + ("only syntax and structure." if mode == "off" else "less than strict."),
        )
    if values.get("language_server") is False:
        out.append(
            "Note: without the language server the type checks of the gate rely on mypy alone.",
        )
    command = values.get("test_command")
    if isinstance(command, str):
        out.append(
            f"Note: run_tests will start `{command}` (with the targets appended) in the sandbox.",
        )
    return out


def describe(proposal: proposals.Proposal, *, long: bool) -> str:
    """Return one proposal as text (`long`: with the reason, the user and the project, for the command line)."""
    changes = "; ".join(
        f"{k} = {'(clear)' if v is None else effective.shown(v)}"
        for k, v in proposal.changes.items()
    )
    head = f"{proposal.id}  {proposal.status}  {changes}"
    if not long:
        return head
    decided = (
        f"\n  {proposal.status} by {proposal.decided_by} ({proposal.via}) at {proposal.decided_at}"
        if proposal.status != proposals.PENDING
        else ""
    )
    return (
        f"{head}\n  project: {proposal.root}\n  proposed by {proposal.proposed_by} at {proposal.created}\n  reason: {proposal.reason or '(none)'}"
        + decided
    )
