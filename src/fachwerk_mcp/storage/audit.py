# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The audit log: one JSON line for every change of a setting (who proposed, who confirmed, old and new value, when).

The file lives in the state directory of the server, never in a project. It is append only (a line is one `write` in append mode, so two processes do not mix their
lines), readable by the user alone (mode 0600), and holds no secrets: values of settings are paths, names and patterns, and the reason text is cut short.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

FILE_NAME: Final = "audit.jsonl"
#: the longest text of one field; a longer one is cut (a reason is a sentence, not a document)
FIELD_LIMIT: Final = 400


def _clip(value: Any) -> Any:  # noqa: ANN401 - a JSON value of any kind
    """Return the value with every text cut to `FIELD_LIMIT` (lists and tables are cut inside)."""
    if isinstance(value, str):
        return value if len(value) <= FIELD_LIMIT else value[:FIELD_LIMIT] + "..."
    if isinstance(value, list | tuple):
        return [_clip(item) for item in value[:200]]
    if isinstance(value, dict):
        return {str(key): _clip(item) for key, item in value.items()}
    return value


def _now() -> dt.datetime:
    """Return the current time (UTC)."""
    return dt.datetime.now(tz=dt.UTC)


class AuditLog:
    """Appends events to the audit file and reads them back."""

    def __init__(
        self,
        path: Path,
        *,
        clock: Callable[[], dt.datetime] = _now,
    ) -> None:
        """Use `path` (created with the first event); `clock` gives the time of an event (tests pass a fixed one)."""
        self._path = path
        self._clock = clock

    @property
    def path(self) -> Path:
        """The file of the log."""
        return self._path

    def record(self, event: str, **fields: Any) -> None:  # noqa: ANN401 - JSON values
        """Append one event: its name, the time and the fields."""
        line = {"t": self._clock().isoformat(timespec="seconds"), "event": event}
        line.update({key: _clip(value) for key, value in fields.items()})
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = (json.dumps(line, sort_keys=True) + "\n").encode()
        handle = os.open(
            self._path,
            os.O_WRONLY | os.O_APPEND | os.O_CREAT,
            0o600,
        )
        try:
            os.write(handle, data)
        finally:
            os.close(handle)

    def read(self) -> list[dict[str, Any]]:
        """Return all events (a damaged line is left out)."""
        try:
            text = self._path.read_text(encoding="utf-8")
        except OSError:
            return []
        events = []
        for line in text.splitlines():
            try:
                found = json.loads(line)
            except ValueError:
                continue
            if isinstance(found, dict):
                events.append(found)
        return events
