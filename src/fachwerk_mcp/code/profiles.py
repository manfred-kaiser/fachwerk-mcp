# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Named tool profiles for external clients: what a conversation may do, in one word.

| Profile | code tools | memories | commands | questions of the client |
|---|---|---|---|---|
| `read` | read | read | no | n/a |
| `plan` | read | read and write | no | n/a |
| `edit` | read and change | read and write | no | as the client decides |
| `auto` | read, change and run | read and write | yes (sandbox) | the tools do not claim to be destructive, so a client does not ask |

A profile can only **restrict** what the level of the token allows (`read` < `write` < `run`); it never widens it. The profile comes from the token, else from the
setting `profile` of the project (`project_settings.py`); with neither the level alone decides. A project can also set `read_only = true` and
a list `exclude_tools` (tools that are not offered at all).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    """What a profile allows: changing code, running commands, writing memories, and whether the tools carry a destructive hint."""

    name: str
    summary: str
    write: bool
    run: bool
    memory_write: bool
    quiet: bool = False


PROFILES = {
    p.name: p
    for p in (
        Profile(
            "read",
            "read only: code, git, memories",
            write=False,
            run=False,
            memory_write=False,
        ),
        Profile(
            "plan",
            "read and write memories, do not change the code",
            write=False,
            run=False,
            memory_write=True,
        ),
        Profile(
            "edit",
            "read, change code and write memories, no commands",
            write=True,
            run=False,
            memory_write=True,
        ),
        Profile(
            "auto",
            "everything including commands in the sandbox; the tools do not report themselves as destructive, so the client does not ask",
            write=True,
            run=True,
            memory_write=True,
            quiet=True,
        ),
    )
}
ALIASES = {
    "no questions": "auto",
    "no-questions": "auto",
}
#: what the level of a token allows when no profile restricts it
LEVEL_RIGHTS = {
    "read": (False, False),
    "write": (True, False),
    "run": (True, True),
    "run-unsandboxed": (True, True),
}


@dataclass(frozen=True)
class Rights:
    """The rights of a conversation after the level, the profile and the settings of the project were put together."""

    name: str
    write: bool
    run: bool
    memory_write: bool
    quiet: bool
    #: tools that are not offered (names without the prefix `code_`)
    excluded: frozenset[str]
    #: why a request was narrowed (shown by `server_info`)
    notes: tuple[str, ...] = ()


def find(name: str) -> Profile | None:
    """Return the profile with this name (or an alias, case ignored); None when there is none."""
    key = name.strip().lower()
    key = ALIASES.get(key, key).lower()
    return next((p for p in PROFILES.values() if p.name.lower() == key), None)


def normalize(names: frozenset[str]) -> frozenset[str]:
    """Return tool names without the prefix `code_`."""
    return frozenset(n.removeprefix("code_") for n in names)


def effective(
    level: str,
    *,
    profile: str = "",
    read_only: bool = False,
    exclude: frozenset[str] = frozenset(),
) -> Rights:
    """Return the rights for a token level, a requested profile (token or project setting), `read_only` of the project and the excluded tools."""
    can_write, can_run = LEVEL_RIGHTS.get(level, (False, False))
    notes: list[str] = []
    chosen = find(profile) if profile else None
    if profile and chosen is None:
        notes.append(f"Profile {profile!r} is unknown and ignored.")
    if chosen is None:
        name = {"read": "read", "write": "edit", "run": "edit + commands"}.get(
            level,
            level,
        )
        write, run, memory_write, quiet = can_write, can_run, can_write, False
    else:
        name = chosen.name
        write, run = chosen.write and can_write, chosen.run and can_run
        memory_write, quiet = chosen.memory_write, chosen.quiet and run
        if chosen.write and not can_write:
            notes.append(
                f"Profile {chosen.name!r} wanted to change code; the level {level!r} of the token does not allow it.",
            )
        if chosen.run and not can_run:
            notes.append(
                f"Profile {chosen.name!r} wanted to run commands; the level {level!r} of the token does not allow it.",
            )
    if read_only:
        if write or run:
            notes.append("The project is set to read only.")
        write = run = quiet = False
        name = f"{name} (read only)"
    return Rights(
        name,
        write,
        run,
        memory_write,
        quiet,
        normalize(exclude),
        tuple(notes),
    )
