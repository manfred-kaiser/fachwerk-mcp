# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The parts of `fachwerk-mcp remove` that are not about one client: which clients have an entry, asking what to remove, and forgetting the Python that `init --python` remembered.

`install.unconfigure` takes the entry of one client out; this module finds what there is to take out and removes the setting of the user, which `init` keeps outside the project.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from fachwerk_mcp.clients import config_lines, install
from fachwerk_mcp.projectconfig import store

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs

#: the name `remove` gives the remembered Python in its answer (next to the clients)
PYTHON: Final = "python"


def with_entry(project: Path) -> list[str]:
    """Return the clients that hold an entry of the server for the project (the one init writes or another one), without Zed, for which init writes nothing."""
    return [
        client
        for client in config_lines.CLIENTS
        if client != "zed"
        and install.connection(client, project)[0]
        in (install.CONNECTED, install.DIFFERENT, install.FAILING)
    ]


def remembered_python(dirs: Dirs, project: Path) -> str:
    """Return the Python remembered for the project (empty when there is none, or the settings file is damaged)."""
    try:
        value = store.SettingsFile(dirs.project_config(project)).get(("python",))
    except store.StoreError:
        return ""
    return value if isinstance(value, str) else ""


def forget_python(dirs: Dirs, project: Path, *, dry_run: bool) -> install.Outcome:
    """Forget the Python remembered for the project (the settings file goes when nothing else is in it); the server then finds the Python by itself again."""
    settings = store.SettingsFile(dirs.project_config(project))
    try:
        current = settings.get(("python",))
    except store.StoreError as error:
        return install.Outcome(PYTHON, install.STATUS_FAILED, str(error))
    if not current:
        return install.Outcome(
            PYTHON, install.STATUS_ABSENT, "no Python is remembered for this project"
        )
    if dry_run:
        return install.Outcome(PYTHON, install.STATUS_WOULD_REMOVE, f"forget {current}")
    try:
        settings.apply({("python",): None})
        if not settings.read():
            settings.path.unlink(missing_ok=True)
    except OSError as error:
        return install.Outcome(PYTHON, install.STATUS_FAILED, str(error))
    return install.Outcome(
        PYTHON,
        install.STATUS_REMOVED,
        f"forgot {current}; the server finds the Python by itself again",
    )


#: what the question adds for a client whose entry is not in the project
GLOBAL: Final = {
    "codex": " (in your Codex configuration, which holds it for every project)",
}


def ask(dirs: Dirs, project: Path) -> tuple[list[str], bool]:
    """Ask on a terminal which of the entries to remove (nothing is the default): each client that has one, and the remembered Python; stops at the end of the input."""
    chosen: list[str] = []
    for client in with_entry(project):
        try:
            answer = input(
                f"Remove the entry of {client}{GLOBAL.get(client, '')}? [y/N] "
            )
        except EOFError:
            return chosen, False
        if answer.strip().lower() in ("y", "yes"):
            chosen.append(client)
    python = remembered_python(dirs, project)
    if not python:
        return chosen, False
    try:
        answer = input(f"Forget the remembered Python ({python})? [y/N] ")
    except EOFError:
        return chosen, False
    return chosen, answer.strip().lower() in ("y", "yes")
