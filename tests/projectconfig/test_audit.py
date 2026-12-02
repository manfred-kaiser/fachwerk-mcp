# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The audit log: append only, readable by the user alone, no long texts."""

from __future__ import annotations

import datetime as dt
import stat
from typing import TYPE_CHECKING

from fachwerk_mcp.storage import audit

if TYPE_CHECKING:
    from fachwerk_mcp.storage.dirs import Dirs


def fixed() -> dt.datetime:
    return dt.datetime(2026, 12, 2, 9, 30, 15, tzinfo=dt.UTC)


def test_events_are_appended_in_order_with_the_time(dirs: Dirs) -> None:
    log = audit.AuditLog(dirs.audit_file, clock=fixed)
    log.record("config.changed", key="ignore", old=None, new=["a/"])
    log.record("config.rejected", id="abc")
    first, second = log.read()
    assert first == {
        "t": "2026-12-02T09:30:15+00:00",
        "event": "config.changed",
        "key": "ignore",
        "old": None,
        "new": ["a/"],
    }
    assert second["event"] == "config.rejected"
    assert stat.S_IMODE(dirs.audit_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(dirs.audit_file.parent.stat().st_mode) == 0o700


def test_a_long_text_is_cut_and_a_damaged_line_is_left_out(dirs: Dirs) -> None:
    log = audit.AuditLog(dirs.audit_file, clock=fixed)
    log.record("x", reason="r" * 5000, many=["w" * 900] * 500)
    with dirs.audit_file.open("a") as stream:
        stream.write("broken\n[1]\n")
    (event,) = log.read()
    assert len(event["reason"]) == audit.FIELD_LIMIT + 3
    assert len(event["many"]) == 200
    assert len(event["many"][0]) == audit.FIELD_LIMIT + 3


def test_reading_a_missing_log_gives_nothing(dirs: Dirs) -> None:
    assert not audit.AuditLog(dirs.audit_file).read()
