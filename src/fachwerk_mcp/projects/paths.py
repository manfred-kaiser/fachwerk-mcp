# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Paths inside a project: a path can never leave its root and never reach a secret file."""

from __future__ import annotations

import fnmatch
from pathlib import Path, PurePosixPath
from typing import Final

DEFAULT_PROTECTED: Final = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    ".netrc",
    ".pypirc",
    "credentials*.json",
)
"""File name patterns the tools refuse to read or write, whatever the access level."""


class PathNotAllowedError(ValueError):
    """The path leaves the project root, points into `.git`, or names a protected file."""


def is_protected(path: PurePosixPath, extra: tuple[str, ...] = ()) -> bool:
    """Whether a relative path names a secret file or lies inside `.git`."""
    if ".git" in path.parts:
        return True
    patterns = (*DEFAULT_PROTECTED, *extra)
    return any(
        fnmatch.fnmatchcase(part, pattern)
        for part in path.parts
        for pattern in patterns
    )


def resolve_inside(
    root: Path, relative: str, extra_protected: tuple[str, ...] = ()
) -> Path:
    """Resolve `relative` below `root`, following links, and refuse anything outside or protected.

    The check is made on the resolved target, so a link pointing out of the root is refused
    even though its own name looks harmless.
    """
    if not relative or "\x00" in relative:
        msg = "empty or invalid path"
        raise PathNotAllowedError(msg)
    given = Path(relative)
    if given.is_absolute():
        msg = f"{relative}: give the path relative to the project root"
        raise PathNotAllowedError(msg)
    real_root = root.resolve()
    target = (real_root / given).resolve()
    try:
        inside = target.relative_to(real_root)
    except ValueError:
        msg = f"{relative}: outside the project"
        raise PathNotAllowedError(msg) from None
    if is_protected(PurePosixPath(*inside.parts), extra_protected) or is_protected(
        PurePosixPath(*given.parts), extra_protected
    ):
        msg = f"{relative}: protected file"
        raise PathNotAllowedError(msg)
    return target
