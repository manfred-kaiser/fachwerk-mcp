# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The version of the checking tool a project was last judged with, and the warning when it changes.

ruff is a dependency with a version range, so the same change can get another verdict after an update. The server does not pin it; it records per project which release
of ruff ran and says so when that changes:

- The record is written at the first call of a project (nothing recorded yet) and again when the user accepts the new version (`fachwerk-mcp gate accept-versions`). It lives
  in the state folder of the project (`Dirs.tool_versions_file`), never in the project.
- When the version differs, the first answer of a session for the project carries a warning (`SessionWarnings`), and `fachwerk` with the topic `info` and `fachwerk-mcp gate versions` show the
  difference. The warning does not block anything.
- Only the user accepts new versions. There is no tool for it, and `config` refuses the key (`projectconfig.keys`).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from fachwerk_mcp.code import light
from fachwerk_mcp.storage.audit import AuditLog

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from fachwerk_mcp.storage.dirs import Dirs

logger = logging.getLogger(__name__)

#: what an entry that is gone or not installed shows
ABSENT: Final = "(none)"
FIRST_USE: Final = "first use of the project"
ACCEPTED: Final = "accepted by the user"
MEANING: Final = (
    "What this means: the same change can get another verdict than before. A new release can add rules or change existing ones, so the gate can report findings it "
    "accepted before. Your own checks (CI) may use another version and judge differently. This warning does not block anything."
)


def _now() -> dt.datetime:
    """Return the current time (UTC)."""
    return dt.datetime.now(tz=dt.UTC)


@dataclass(frozen=True)
class Recorded:
    """The versions recorded for a project: per tool the version, when and why."""

    versions: dict[str, str]
    recorded: str = ""
    reason: str = ""


@dataclass(frozen=True)
class Difference:
    """One entry whose version is not the recorded one (`ABSENT` when it was not recorded or is not used now)."""

    name: str
    old: str
    new: str

    def line(self) -> str:
        """Return the difference as one line of a list."""
        return f"- {self.name}: {self.old} -> {self.new}"


# --------------------------------------------------------------------------------------------------------------------------- what runs now
def current() -> dict[str, str]:
    """Return what the gate judges with: the version of the ruff of the server."""
    return {"ruff": light.ruff_version()}


def compare(old: Mapping[str, str], new: Mapping[str, str]) -> list[Difference]:
    """Return the entries whose version differs (an entry only on one side is a difference too)."""
    return [
        Difference(name, old.get(name, ABSENT), new.get(name, ABSENT))
        for name in sorted(set(old) | set(new))
        if old.get(name, ABSENT) != new.get(name, ABSENT)
    ]


# --------------------------------------------------------------------------------------------------------------------------- the record
def read(dirs: Dirs, root: Path) -> Recorded | None:
    """Return the record of a project (None: nothing recorded, or the file is damaged)."""
    try:
        data = json.loads(dirs.tool_versions_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("versions"), dict):
        return None
    return Recorded(
        {str(k): str(v) for k, v in data["versions"].items()},
        str(data.get("recorded", "")),
        str(data.get("reason", "")),
    )


def write(dirs: Dirs, root: Path, recorded: Recorded) -> None:
    """Write the record of a project atomically, readable by the user alone (mode 0600)."""
    path = dirs.tool_versions_file(root)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = {
        "project": str(root),
        "recorded": recorded.recorded,
        "reason": recorded.reason,
        "versions": recorded.versions,
    }
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".versions-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
        Path(temporary).chmod(0o600)
        Path(temporary).replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            Path(temporary).unlink()
        raise


def record(
    dirs: Dirs,
    root: Path,
    reason: str,
    *,
    by: str,
    via: str,
    clock: Callable[[], dt.datetime] = _now,
) -> tuple[Recorded, list[Difference]]:
    """Record the versions the gate runs with now, audited; returns the record and what changed against the one before."""
    versions = current()
    before = read(dirs, root)
    changed = compare(before.versions, versions) if before else []
    done = Recorded(versions, clock().isoformat(timespec="seconds"), reason)
    write(dirs, root, done)
    AuditLog(dirs.audit_file, clock=clock).record(
        "gate.versions_accepted" if reason == ACCEPTED else "gate.versions_recorded",
        project=str(root),
        reason=reason,
        versions=versions,
        old=before.versions if before else None,
        confirmed_by=by,
        via=via,
    )
    return done, changed


# --------------------------------------------------------------------------------------------------------------------------- what the user and the model are told
def accept_hint(root: Path) -> str:
    """Return how the user accepts the new versions."""
    return f"To accept them: `fachwerk-mcp gate accept-versions --project {root}` (`fachwerk-mcp gate versions` shows them). Only the user can do this, no tool can."


def warning_text(root: Path, before: Recorded, changed: list[Difference]) -> str:
    """Return the warning about versions that differ from the record: each entry with the old and the new version, what it means, and how to accept them."""
    when = before.recorded or "an earlier run"
    why = f", {before.reason}" if before.reason else ""
    return "\n".join(
        [
            f"WARNING: the checking tool of the write gate differs from the version recorded for this project (recorded {when}{why}):",
            *(d.line() for d in changed),
            MEANING,
            accept_hint(root),
            "Tell the user about this warning; it is shown once in this session.",
        ]
    )


def describe(found: Mapping[str, Any]) -> str:
    """Return a table of versions as one line (`ruff 0.17.1, pylint 4.0.2`)."""
    return ", ".join(f"{k} {v}" for k, v in found.items())


@dataclass(frozen=True)
class Status:
    """The state of the versions of a project: the record (None when there was none), what runs now, and the differences."""

    before: Recorded | None
    now: dict[str, str]
    changed: list[Difference] = field(default_factory=list)

    def lines(self, root: Path) -> list[str]:
        """Return the state as lines for `fachwerk` with the topic `info` and `fachwerk-mcp gate versions`."""
        if self.before is None:
            return [
                "Tool versions: nothing recorded yet (the first call of the project records them). Now: "
                + describe(self.now)
            ]
        head = f"Tool versions recorded {self.before.recorded or '(no time)'}" + (
            f" ({self.before.reason})" if self.before.reason else ""
        )
        if not self.changed:
            return [f"{head}: the gate runs with them ({describe(self.now)})"]
        return [
            f"{head}: DIFFERENT now, the gate can judge differently than before:",
            *(d.line() for d in self.changed),
            accept_hint(root),
        ]


def status(dirs: Dirs, root: Path) -> Status:
    """Return the record of a project, what the gate runs with now, and the differences."""
    before = read(dirs, root)
    now = current()
    return Status(before, now, compare(before.versions, now) if before else [])


def _stamp(found: Recorded | None) -> str:
    """Return what identifies a record (its time and versions; empty for none): a warning made against another record is out of date."""
    if found is None:
        return ""
    return json.dumps([found.recorded, found.versions], sort_keys=True)


@dataclass
class SessionWarnings:
    """The warning about changed versions, once per session for each (project, caller): the first answer that reaches the model carries it.

    The first call of a project with nothing recorded records the versions and warns about nothing. The comparison is made once per (project, caller) in a session; the
    warning is kept until an answer carried it (a refused call does not use it up), and dropped when the record changed meanwhile (the user accepted the versions).
    """

    dirs: Dirs
    clock: Callable[[], dt.datetime] = _now
    #: per (project, caller): the record the warning was made against (`_stamp`), and the warning (empty: nothing to say)
    _notes: dict[tuple[Path, str], tuple[str, str]] = field(default_factory=dict)
    _shown: set[tuple[Path, str]] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def pending(self, root: Path, who: str) -> str:
        """Return the warning for (project, caller) when it was not shown in this session yet (empty when there is nothing to say); blocking, run it in a worker thread."""
        key = (root, who)
        with self._lock:
            if key in self._shown:
                return ""
            known = self._notes.get(key)
        if known is not None:
            stamp, note = known
            if not note:
                return ""
            if _stamp(read(self.dirs, root)) == stamp:
                return note
        found = self._check(root)
        with self._lock:
            self._notes[key] = found
        return found[1]

    def shown(self, root: Path, who: str) -> None:
        """Mark the warning of (project, caller) as delivered: it is not shown again in this session."""
        with self._lock:
            self._shown.add((root, who))

    def _check(self, root: Path) -> tuple[str, str]:
        """Compare the versions of the project with the record (record them when there is none); returns the time of the record and the warning. A failure to tell is logged and says nothing."""
        try:
            before = read(self.dirs, root)
            if before is None:
                done, _ = record(
                    self.dirs,
                    root,
                    FIRST_USE,
                    by="server",
                    via="first call",
                    clock=self.clock,
                )
                return _stamp(done), ""
            changed = compare(before.versions, current())
        except (OSError, ValueError) as error:
            logger.warning("cannot compare the tool versions of %s: %s", root, error)
            return "", ""
        return _stamp(before), (warning_text(root, before, changed) if changed else "")
