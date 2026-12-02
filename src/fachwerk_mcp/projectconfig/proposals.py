# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The log of the proposals: proposed, then approved or rejected.

One append-only file for all projects (`Dirs.proposals_file`, mode 0600, outside every project). The server writes proposals into it, the user decides them on the
command line (`fachwerk-mcp config approve|reject`, another process), so the state of a proposal is whatever the lines say when they are read in order. A line is
written with one `write` in append mode; two processes do not mix their lines.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import secrets
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

PENDING: Final = "pending"
APPROVED: Final = "approved"
REJECTED: Final = "rejected"
ID_BYTES: Final = 3
REASON_LIMIT: Final = 400


class ProposalError(ValueError):
    """A proposal is unknown, ambiguous or already decided."""


def _now() -> dt.datetime:
    """Return the current time (UTC)."""
    return dt.datetime.now(tz=dt.UTC)


def digest_of(root: str, changes: dict[str, Any]) -> str:
    """Return a short identifier of what a proposal asks for (the same change for the same project has the same one)."""
    text = json.dumps([root, changes], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Proposal:
    """A proposed change of the settings of one project and what became of it."""

    id: str
    root: str
    changes: dict[str, Any]
    reason: str
    proposed_by: str
    created: str
    status: str = PENDING
    decided_by: str = ""
    decided_at: str = ""
    #: how the user decided: `elicitation` (the client asked) or `cli` (the command line)
    via: str = ""

    @property
    def digest(self) -> str:
        """The identifier of what it asks for."""
        return digest_of(self.root, self.changes)


class ProposalLog:
    """Reads and appends the lines of the proposals file."""

    def __init__(
        self,
        path: Path,
        *,
        clock: Callable[[], dt.datetime] = _now,
    ) -> None:
        """Use `path` (created with the first proposal); `clock` gives the time of an event."""
        self._path = path
        self._clock = clock

    def _append(self, line: dict[str, Any]) -> None:
        """Append one line."""
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = (json.dumps(line, sort_keys=True) + "\n").encode()
        handle = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(handle, data)
        finally:
            os.close(handle)

    def _stamp(self) -> str:
        return self._clock().isoformat(timespec="seconds")

    def all(self) -> list[Proposal]:
        """Return every proposal in the order they were made, with the state the lines give them (a damaged line is left out)."""
        try:
            text = self._path.read_text(encoding="utf-8")
        except OSError:
            return []
        found: dict[str, Proposal] = {}
        for raw in text.splitlines():
            try:
                line = json.loads(raw)
                event = line["event"]
                if event == "proposed":
                    found[line["id"]] = Proposal(
                        line["id"],
                        line["root"],
                        dict(line["changes"]),
                        line.get("reason", ""),
                        line.get("by", ""),
                        line.get("t", ""),
                    )
                elif event == "decided" and line["id"] in found:
                    found[line["id"]] = replace(
                        found[line["id"]],
                        status=line["status"],
                        decided_by=line.get("by", ""),
                        decided_at=line.get("t", ""),
                        via=line.get("via", ""),
                    )
            except (ValueError, KeyError, TypeError):
                continue
        return list(found.values())

    def get(self, ident: str) -> Proposal:
        """Return the proposal with this id (a unique beginning of it is enough)."""
        matches = [p for p in self.all() if p.id.startswith(ident.strip())]
        if not ident.strip() or not matches:
            msg = f"no proposal {ident!r}"
            raise ProposalError(msg)
        if len(matches) > 1:
            msg = f"{ident!r} fits several proposals; give more of the id"
            raise ProposalError(msg)
        return matches[0]

    def add(
        self,
        root: str,
        changes: dict[str, Any],
        reason: str,
        proposed_by: str,
    ) -> Proposal:
        """Record a new proposal (pending). A pending proposal for the same change of the same project is returned instead of a second one."""
        digest = digest_of(root, changes)
        for existing in self.all():
            if existing.status == PENDING and existing.digest == digest:
                return existing
        proposal = Proposal(
            secrets.token_hex(ID_BYTES),
            root,
            changes,
            reason[:REASON_LIMIT],
            proposed_by,
            self._stamp(),
        )
        self._append(
            {
                "event": "proposed",
                "id": proposal.id,
                "root": root,
                "changes": changes,
                "reason": proposal.reason,
                "by": proposed_by,
                "t": proposal.created,
            },
        )
        return proposal

    def decide(self, ident: str, status: str, decided_by: str, via: str) -> Proposal:
        """Record the decision of the user on a pending proposal (`ProposalError` when it is unknown or already decided)."""
        found = self.get(ident)
        if found.status != PENDING:
            msg = f"proposal {found.id} is already {found.status}"
            raise ProposalError(msg)
        stamp = self._stamp()
        self._append(
            {
                "event": "decided",
                "id": found.id,
                "status": status,
                "by": decided_by,
                "via": via,
                "t": stamp,
            },
        )
        return replace(
            found,
            status=status,
            decided_by=decided_by,
            decided_at=stamp,
            via=via,
        )

    def rejected_since(self, root: str, changes: dict[str, Any], since: str) -> bool:
        """Tell whether the same change for the same project was rejected after `since` (an ISO time): the model is not asked again."""
        digest = digest_of(root, changes)
        return any(
            p.status == REJECTED and p.digest == digest and p.decided_at >= since
            for p in self.all()
        )

    def listing(self, root: str | None = None) -> list[Proposal]:
        """Return the proposals of one project (or all), newest last."""
        return [p for p in self.all() if root is None or p.root == root]
