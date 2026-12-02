# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The two small records the write tools hand around: a finished `Change` and a planned `Plan`."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Change:
    """One file a tool changed (`before` None: a new file, `after` None: a deleted file), with a one-line summary and the result of the check."""

    rel: str
    before: str | None
    after: str | None
    summary: str = ""
    check: str = ""


@dataclass
class Plan:
    """One planned edit of a text in memory: the new text, what the gate must hold it to (`expect`, `intended`) and a note for the answer."""

    after: str
    expect: tuple[str, str] | None = None
    intended: dict[str, str] = field(default_factory=dict)
    note: str = ""
    #: the code the model sent was formatted (indentation, layout) before it went into the text
    formatted: bool = False
