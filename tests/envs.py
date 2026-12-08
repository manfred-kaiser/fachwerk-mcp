# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""A fake Python environment on disk, for the tests that need an interpreter to exist but never run it."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def fake_python(folder: Path, *, cfg: bool = False) -> Path:
    """Create `bin/python` (an empty executable file) in `folder`, with a `pyvenv.cfg` when `cfg` is true, and return the file."""
    python = folder / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    python.chmod(0o755)
    if cfg:
        (folder / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    return python
