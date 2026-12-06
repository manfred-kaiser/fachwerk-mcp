# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Several projects in one server: which roots are allowed and the state kept for each project."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import anyio

from fachwerk_mcp.projects import git

if TYPE_CHECKING:
    from fachwerk_mcp.settings import Settings
    from fachwerk_mcp.storage.dirs import Dirs


class ProjectError(ValueError):
    """The project is unknown, not allowed, or gone."""


@dataclass
class Project:
    """One project root with its state; calls into one project run one after the other."""

    root: Path
    cache_dir: Path
    lock: anyio.Lock = field(default_factory=anyio.Lock)

    @property
    def name(self) -> str:
        """The folder name, used to refer to the project."""
        return self.root.name


class ProjectRegistry:
    """Allow-list of roots and the `Project` objects created from it, keyed by resolved path."""

    def __init__(self, settings: Settings, dirs: Dirs) -> None:
        """Remember the allow-list; projects are created on first use."""
        self._roots = tuple(root.resolve() for root in settings.roots)
        self._dirs = dirs
        self._projects: dict[Path, Project] = {}

    @property
    def roots(self) -> tuple[Path, ...]:
        """The allowed roots."""
        return self._roots

    def resolve(
        self, project: str | None, narrowed_to: tuple[Path, ...] | None = None
    ) -> Project:
        """Return the project named by `project` (a folder name or a path).

        Without a name the single allowed root is used. `narrowed_to` further restricts the
        allow-list (the roots of one access token).
        """
        allowed = self._narrow(narrowed_to)
        if not allowed:
            msg = "no project is available to this caller"
            raise ProjectError(msg)
        root = self._pick(project, allowed)
        if not root.is_dir():
            self._projects.pop(root, None)
            msg = f"the project folder {root} no longer exists"
            raise ProjectError(msg)
        found = self._projects.get(root)
        if found is None:
            found = Project(root=root, cache_dir=self._dirs.project_cache(root))
            self._projects[root] = found
        return found

    def available(
        self, narrowed_to: tuple[Path, ...] | None = None
    ) -> tuple[Path, ...]:
        """Return the roots this caller may use (all allowed roots, or those of its token)."""
        return self._narrow(narrowed_to)

    def _narrow(self, narrowed_to: tuple[Path, ...] | None) -> tuple[Path, ...]:
        if narrowed_to is None:
            return self._roots
        wanted = {path.resolve() for path in narrowed_to}
        return tuple(root for root in self._roots if root in wanted)

    def _pick(self, project: str | None, allowed: tuple[Path, ...]) -> Path:
        if project is None:
            if len(allowed) == 1:
                return allowed[0]
            names = ", ".join(sorted(root.name for root in allowed))
            msg = f"several projects are available, name one with `project`: {names}"
            raise ProjectError(msg)
        by_name = [root for root in allowed if root.name == project]
        if len(by_name) == 1:
            return by_name[0]
        if len(by_name) > 1:
            msg = f"the name {project!r} is ambiguous; give the full path"
            raise ProjectError(msg)
        candidate = Path(project).expanduser()
        if not candidate.is_absolute():
            names = ", ".join(sorted(root.name for root in allowed))
            msg = f"unknown project {project!r}; available: {names}"
            raise ProjectError(msg)
        return self._check_allowed(candidate.resolve(), allowed)

    @staticmethod
    def _check_allowed(candidate: Path, allowed: tuple[Path, ...]) -> Path:
        if candidate in allowed:
            return candidate
        # A git worktree of an allowed repository is allowed too: it has its own state.
        shared = git.common_dir(candidate) if candidate.is_dir() else None
        if shared is not None and any(
            git.common_dir(root) == shared for root in allowed
        ):
            return candidate
        roots = ", ".join(str(root) for root in allowed) or "none"
        msg = (
            f"{candidate} is not an allowed project. allowed projects: {roots}. "
            "Start the server with --root <path> (repeatable) to allow another project, "
            "or start your client in the project folder."
        )
        raise ProjectError(msg)
