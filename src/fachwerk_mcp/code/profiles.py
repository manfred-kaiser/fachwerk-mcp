# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Named tool profiles for external clients: what a conversation may do, in one word.

| Profile | code tools | settings proposals | questions of the client |
|---|---|---|---|
| `read` | read | no | n/a |
| `plan` | read | yes | n/a |
| `edit` | read and change | yes | as the client decides |
| `auto` | read and change | yes | the tools do not claim to be destructive, so a client does not ask |

A profile can only **restrict** what the level of the token allows (`read` < `write`); it never widens it. The profile comes from the token, else from the
setting `profile` of the project (`project_settings.py`); with neither the level alone decides. A project can also set `read_only = true` and
a list `exclude_tools` (tools that are not offered at all).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    """What a profile allows: changing code, proposing settings, and whether the tools carry a destructive hint."""

    name: str
    summary: str
    write: bool
    propose: bool
    quiet: bool = False


PROFILES = {
    p.name: p
    for p in (
        Profile(
            "read",
            "read only",
            write=False,
            propose=False,
        ),
        Profile(
            "plan",
            "read and propose settings, do not change the code",
            write=False,
            propose=True,
        ),
        Profile(
            "edit",
            "read, change code and propose settings",
            write=True,
            propose=True,
        ),
        Profile(
            "auto",
            "read, change code and propose settings; the tools do not report themselves as destructive, so the client does not ask",
            write=True,
            propose=True,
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
    "read": False,
    "write": True,
}


@dataclass(frozen=True)
class Rights:
    """The rights of a conversation after the level, the profile and the settings of the project were put together."""

    name: str
    write: bool
    propose: bool
    quiet: bool
    #: tools that are not offered (names without the prefix `code_`)
    excluded: frozenset[str]
    #: why a request was narrowed (shown by `fachwerk` with the topic `info`)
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
    can_write = LEVEL_RIGHTS.get(level, False)
    notes: list[str] = []
    chosen = find(profile) if profile else None
    if profile and chosen is None:
        notes.append(f"Profile {profile!r} is unknown and ignored.")
    if chosen is None:
        name = {"read": "read", "write": "edit"}.get(level, level)
        write, propose, quiet = can_write, can_write, False
    else:
        name = chosen.name
        write = chosen.write and can_write
        propose, quiet = chosen.propose, chosen.quiet and write
        if chosen.write and not can_write:
            notes.append(
                f"Profile {chosen.name!r} wanted to change code; the level {level!r} of the token does not allow it.",
            )
    if read_only:
        if write:
            notes.append("The project is set to read only.")
        write = quiet = False
        name = f"{name} (read only)"
    return Rights(
        name,
        write,
        propose,
        quiet,
        normalize(exclude),
        tuple(notes),
    )
