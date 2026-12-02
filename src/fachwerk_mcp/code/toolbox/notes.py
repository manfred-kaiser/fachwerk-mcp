# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The notes of a run and the summary of what was read: `note`, `notes_text`, `reads_summary`."""

from __future__ import annotations

from fachwerk_mcp.code.toolbox.constants import NOTES_LIMIT
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

#: the longest note (characters); longer text is cut
NOTE_LENGTH = 400
#: how many files `reads_summary` names
READS_SHOWN = 10


class Notes(ToolboxSurface):
    """What the model keeps in mind during a run, and what it has read."""

    def note(self, text: str) -> str:
        """Keep a short finding for the rest of the run (the notes are capped; the oldest go first).

        Use it for a fact you will need later and would otherwise have to look up again. Returns how much of the note space is used.
        """
        self.notes.append(" ".join(text.split())[:NOTE_LENGTH])
        while sum(len(item) for item in self.notes) > NOTES_LIMIT:
            self.notes.pop(0)
        used = sum(len(item) for item in self.notes)
        return f"Noted ({used} of {NOTES_LIMIT} characters used)."

    def notes_text(self) -> str:
        """Return the saved notes as a block for the instructions, or an empty string."""
        if not self.notes:
            return ""
        return "Your notes from this run:\n" + "\n".join(
            f"- {item}" for item in self.notes
        )

    def reads_summary(self) -> str:
        """Return a line about which files the model read (`read_file`, `read_symbol`): number of reads and characters."""
        if not self.reads:
            return "Read: no file (index and search only)."
        rows = sorted(self.reads.items(), key=lambda item: -sum(item[1]))
        total = sum(sum(sizes) for sizes in self.reads.values())
        shown = ", ".join(f"{rel} ({len(sizes)}x)" for rel, sizes in rows[:READS_SHOWN])
        more = " ..." if len(rows) > READS_SHOWN else ""
        return f"Read: {len(rows)} files, {total} characters: {shown}{more}"
