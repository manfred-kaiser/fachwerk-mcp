# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Set-up of the tests of `git_tools`, `deleting`, `moving` and `running`: a small project, a git repository and a toolbox built from these mixins.

The mixins call methods of other topic modules (`write`, `_commit`, `check`, `_batch_*`, `_target_places`, `_tell_servers`). `Harness` stands in for them with small
test doubles that follow the real ones (they write through the gate of the project, keep the undo history and the list of changes) so the tools can be tested alone.
"""

# ruff: noqa: ARG002, FBT001, FBT002
# The doubles repeat the signatures of the real methods; their bodies use not every argument.
# pylint: disable=abstract-method,unused-argument,duplicate-code  # the two doubles repeat the same few methods; the stubs of ToolboxSurface that no tool of these mixins calls stay unimplemented

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox.deleting import Deleting
from fachwerk_mcp.code.toolbox.files import FileAccess
from fachwerk_mcp.code.toolbox.git_tools import GitTools
from fachwerk_mcp.code.toolbox.helpers import ToolError
from fachwerk_mcp.code.toolbox.moving import Moving
from fachwerk_mcp.code.toolbox.plans import Change
from fachwerk_mcp.code.toolbox.running import Running
from tests.code.miniproject import add_subclasses
from tests.support.projects import target_places, write_files

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from fachwerk_mcp.code.gate_verdict import Verdict
    from fachwerk_mcp.code.refs import RefTarget
    from fachwerk_mcp.code.rename import Place

needs_git = pytest.mark.skipif(
    shutil.which("git") is None, reason="git is not installed"
)

#: the sample project: a package with services, a view that uses them and a test
SOURCES = {
    "shop/__init__.py": "",
    "shop/services.py": (
        '"""Business functions of the shop."""\n'  # 1
        "\n"
        "\n"
        "def published_titles(limit: int = 10) -> list[str]:\n"  # 4
        '    """Return the titles of the published articles."""\n'
        '    return ["a", "b"][:limit]\n'  # 6
        "\n"
        "\n"
        "def count_by_author() -> int:\n"  # 9
        '    """Return a number."""\n'
        "    return 2\n"  # 11
        "\n"
        "\n"
        "def slugify_title(title: str) -> str:\n"  # 14
        '    """Return a simple slug of a title."""\n'
        '    return "-".join(title.lower().split())\n'  # 16
    ),
    "shop/views.py": (
        '"""Views of the shop."""\n'  # 1
        "\n"
        "from shop.services import published_titles\n"  # 3
        "\n"
        "\n"
        "def listing() -> str:\n"  # 6
        '    """Answer with the titles, one per line."""\n'
        '    return "\\n".join(published_titles())\n'  # 8
    ),
    "shop/test_services.py": (
        '"""Tests of the shop services."""\n'
        "\n"
        "from shop.services import slugify_title\n"
        "\n"
        "\n"
        "def test_slugify_title() -> None:\n"
        '    """A title becomes a slug."""\n'
        '    assert slugify_title("Hello World") == "hello-world"\n'
    ),
    "pyproject.toml": '[project]\nname = "shop"\nversion = "0.1.0"\n',
}

#: fixed dates, so that no test depends on the clock
GIT_ENVIRONMENT = {
    "GIT_AUTHOR_DATE": "2026-01-02T03:04:05+0000",
    "GIT_COMMITTER_DATE": "2026-01-02T03:04:05+0000",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


class Harness(GitTools, Deleting, Moving, Running):
    """The four mixins with test doubles for what they call in the other topic modules."""

    def __post_init__(self) -> None:
        """Start the list of what the language servers were told."""
        super().__post_init__()
        #: (files, created, deleted) for every call of `_tell_servers`
        self.told: list[tuple[list[str], bool, bool]] = []

    # -- doubles of the writing module
    def write(
        self,
        rel: str,
        before: str,
        after: str,
        expect: tuple[str, str] | None = None,
        intended: dict[str, str] | None = None,
        *,
        prepared: bool = False,
    ) -> str:
        """Check a text with the gate and write it."""
        verdict = self.gate.check(rel, before, after, expect, intended)
        if verdict.blocked:
            raise ToolError(verdict.blocked)
        return self._commit(rel, before, verdict, expect)

    def _commit(
        self,
        rel: str,
        before: str,
        verdict: Verdict,
        expect: tuple[str, str] | None,
        *,
        follow: bool = True,
    ) -> str:
        """Write a checked text, keep the history and the list of changes."""
        after = verdict.text
        self.files.write(rel, after)
        self.version += 1
        self._push_history([(rel, before or None, after)])
        self.changes.append(Change(rel, before or None, after, verdict.summary))
        if rel.endswith(".py"):
            self.index.refresh(rel)
        self._tell_servers([rel], created=not before)
        return f"{rel} written.\n" + verdict.report()

    def check(
        self,
        path: str,
        all_findings: bool = False,
        existing: bool = False,
    ) -> str:
        """Check a file like the real tool: `path: ` and the report of the gate."""
        del existing  # the double has no baseline to list
        rel = self.files.rel(path)
        text = self.files.read(rel)
        return f"{rel}: " + self.gate.check(rel, text, text).report(text)

    # -- doubles of the batch module
    def _tell_servers(
        self,
        rels: list[str],
        *,
        created: bool = False,
        deleted: bool = False,
    ) -> None:
        """Remember what the language servers would be told."""
        self.told.append((list(rels), created, deleted))

    @contextmanager
    def _planned_texts(self, texts: dict[str, str]) -> Iterator[None]:
        """Do nothing: there is no language server."""
        yield

    def _batch_verdicts(
        self,
        files: list[str],
        original: dict[str, str],
        texts: dict[str, str],
        intended: dict[str, dict[str, str]] | None = None,
        prepared: set[str] | None = None,
    ) -> dict[str, Verdict]:
        """Check every file of the batch with the gate."""
        return {
            rel: self.gate.check(
                rel,
                original[rel],
                texts[rel],
                None,
                (intended or {}).get(rel, {}),
            )
            for rel in files
        }

    def _batch_commit(
        self,
        files: list[str],
        original: dict[str, str],
        verdicts: dict[str, Verdict],
        head: str,
        notes: list[str],
    ) -> str:
        """Write the files as one undo group and return the head, the notes and the reports."""
        mark = len(self.history)
        reports = [
            self._commit(rel, original[rel], verdicts[rel], None, follow=False)
            for rel in files
        ]
        self._merge_history(mark)
        return "\n".join([head, *notes, *reports])

    # -- doubles of the renaming module
    def _family(self, target: RefTarget) -> set[tuple[str, str]]:
        """Return the classes whose members can be the target: its owner class, the project base classes and the subclasses."""
        if not target.owner:
            return set()
        start = (target.rel, target.owner)
        family = {start, *self._ancestors(*start)}
        _classes, subs = self.class_map()
        add_subclasses(family, start, subs)
        return family

    def _target_places(
        self,
        target: RefTarget,
        seconds: float | None = None,
    ) -> tuple[list[Place], bool, dict[str, str]]:
        """Return every place of a definition, whether its name is defined once in the project, and the texts that were read."""
        return target_places(self.files, self.index, target, self._family(target))


def build(root: Path, extra: dict[str, str] | None = None) -> Harness:
    """Write the sample project (and the extra files) into `root` and return a toolbox on it with a gate that needs no external tool."""
    write_files(root, {**SOURCES, **(extra or {})})
    index = Index(root)
    index.build()
    return Harness.create(
        FileAccess(root),
        index,
        python=sys.executable,
        overrides={"profile": "recommended", "steps": ["ast_check"]},
    )


def git(root: Path, *args: str) -> str:
    """Run git in the project with fixed dates and without the configuration of the user; return its output."""
    done = subprocess.run(  # noqa: S603 - `git` with fixed options, no shell
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Tester",
            "-c",
            "user.email=tester@example.org",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "init.defaultBranch=main",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **GIT_ENVIRONMENT},
    )
    return done.stdout


def init_repo(box: Harness) -> Harness:
    """Make the project of the toolbox a git repository with everything committed."""
    git(box.root, "init", "-q")
    git(box.root, "add", "-A")
    git(box.root, "commit", "-q", "-m", "start")
    return box


def text_of(box: Harness, rel: str) -> str:
    """Return the text of a file of the project as it is on disk."""
    return (box.root / rel).read_text(encoding="utf-8")
