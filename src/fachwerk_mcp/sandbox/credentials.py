# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Find the files of a project that look like credentials, so that the sandbox can cover them (`SandboxSpec.hidden`).

The walk goes into hidden folders too (`.config/x/.env`, `.secrets/`), but skips the trees that are huge and hold no credentials of the project:
`.git` (a folder, or the file of a worktree), virtual environments, `node_modules`, tool caches. A folder with a `pyvenv.cfg` is a virtual environment whatever its name (`.env` and
`env` are common names), so it is neither covered nor entered. A folder that is itself secret is covered as a whole and not entered; a link is never
followed (the sandbox does not cover links). What counts as secret is a parameter (`is_secret(path)`, the path relative to the project root with `/`).

Limits: only names are looked at, not the content of a file; a credential file inside a skipped tree stays visible; a file that a command creates
while it runs is not covered (the command made it itself). The list is made for each command: the cost is one `scandir` per folder, one `stat`
per folder (the `pyvenv.cfg` test) and one `is_secret` per entry outside the skipped trees. Standard library only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

#: trees that are not entered: huge, and no credentials of the project (virtual environments are found by their `pyvenv.cfg` too)
SKIPPED_TREES = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "__pypackages__",
        "site-packages",
        "dist-packages",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        ".tox",
        ".nox",
    },
)


def credential_files(
    root: Path,
    is_secret: Callable[[str], bool],
    skipped: Collection[str] = SKIPPED_TREES,
) -> tuple[str, ...]:
    """Return the paths (relative to `root`, sorted) of the files and folders below it that `is_secret` names, in every folder but `skipped` ones."""
    found: list[str] = []
    pending = [""]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(root / folder if folder else root) as entries:
                listing = list(entries)
        except OSError:
            continue
        for entry in listing:
            try:
                if entry.is_symlink():
                    continue
                is_folder = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            rel = f"{folder}/{entry.name}" if folder else entry.name
            if entry.name in skipped or (
                is_folder and Path(entry.path, "pyvenv.cfg").is_file()
            ):
                continue
            if is_secret(rel):
                found.append(rel)
            elif is_folder:
                pending.append(rel)
    return tuple(sorted(found))
