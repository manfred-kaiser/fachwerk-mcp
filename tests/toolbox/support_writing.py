# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Fixtures of the tests of the writing and renaming tools: a small project, a toolbox composed from the two mixins, and gates built from chosen adapters.

`Box` is `Writing` and `Renaming` on `ToolboxSurface` plus the reference tools (the rename needs `_reference_targets` and `_family`) and three small test doubles for what the
overview and the batch module own: `follow_up`, `changed_units` and `_tell_servers`. The doubles record what they were asked, so a test can see what a write passed on.
"""

# pylint: disable=abstract-method  # the stubs of the topic modules that are not under test stay stubs in this toolbox

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from fachwerk_mcp.code.adapter_base import Adapter, Finding, StepResult
from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.pyast import structure_diff
from fachwerk_mcp.code.toolbox.files import FileAccess
from fachwerk_mcp.code.toolbox.references import ReferenceTools
from fachwerk_mcp.code.toolbox.renaming import Renaming
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface
from fachwerk_mcp.code.toolbox.writing import Writing

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.lsp.hub import LspHub

MODELS = '''"""Models of the shop."""


class Article:
    """An article of the shop."""

    def __init__(self, title: str, price: int = 0) -> None:
        """Create the article."""
        self.title = title
        self.price = price
        self.published = False

    def publish(self) -> None:
        """Mark the article as published."""
        self.published = True

    def headline(self, width: int = 40) -> str:
        """Return the title cut at `width` characters."""
        if len(self.title) <= width:
            return self.title
        return self.title[: width - 1] + "…"


class Comment:
    """A comment below an article."""

    def __init__(self, article: Article, text: str = "") -> None:
        """Create the comment."""
        self.article = article
        self.text = text
'''
SERVICES = '''"""Business functions of the shop."""

from pkg.models import Article


def published_titles(rows: list[Article], limit: int = 10) -> list[str]:
    """Return the titles of the published articles."""
    return [row.headline() for row in rows if row.published][:limit]


def slugify_title(title: str) -> str:
    """Return a simple slug of a title."""
    return "-".join(title.lower().split())
'''
VIEWS = '''"""Views of the shop."""

from pkg.models import Article
from pkg.services import published_titles, slugify_title


def list_view(rows: list[Article]) -> str:
    """Answer with the titles, one per line."""
    return "\\n".join(published_titles(rows))


def detail(title: str) -> str:
    """Answer with the slug of the title."""
    return slugify_title(title)
'''
TEST_SERVICES = '''"""Tests of the services."""

from pkg.services import slugify_title


def test_slugify_title() -> None:
    """A title becomes a slug."""
    assert slugify_title("Hello World") == "hello-world"
'''
PYPROJECT = """[project]
name = "shop"
version = "0.1.0"

[tool.black]
line-length = 88

[tool.isort]
profile = "black"

[tool.mypy]
strict = false
check_untyped_defs = true
"""
SOURCES = {
    "pyproject.toml": PYPROJECT,
    "pkg/__init__.py": "",
    "pkg/models.py": MODELS,
    "pkg/services.py": SERVICES,
    "pkg/views.py": VIEWS,
    "tests/test_services.py": TEST_SERVICES,
    "notes.txt": "plain text\n",
}
#: the adapters most tests use: formatting, safe import fixes and the built-in lint (fast, no type checker)
FAST = ("black_api", "isort_api", "ast_check")
#: the same plus mypy before the write
WITH_MYPY = (*FAST, "mypy_api")
HEADLINE = '''    def headline(self, width: int = 30) -> str:
        """Return the title cut at `width` characters."""
        return self.title[:width]
'''
SHOUT = '''    def shout(self) -> str:
        """Return the title in capitals."""
        return self.title.upper()
'''


class Refusing(Adapter):
    """A lint adapter that finds an undefined name (a finding that blocks a write) in the file `rel` as soon as the text contains `marker`."""

    name = "refusing"
    roles = ("lint",)

    def __init__(self, gate: CodeGate, rel: str, marker: str) -> None:
        """Take the file and the text that makes it refuse."""
        super().__init__(gate.project)
        self.rel = rel
        self.marker = marker

    def lint(self, rel: str, text: str) -> StepResult:
        """Answer with one blocking finding for the file and marker of this adapter."""
        if rel == self.rel and self.marker in text:
            line = next(
                n for n, row in enumerate(text.split("\n"), 1) if self.marker in row
            )
            return StepResult(
                findings=[Finding(line, "F821", "Undefined name `refused`", "name")],
            )
        return StepResult()


def build_project(root: Path, extra: dict[str, str] | None = None) -> Path:
    """Write the sample project (and the `extra` files) below `root` and return the resolved root."""
    for rel, text in {**SOURCES, **(extra or {})}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root.resolve()


class Box(Writing, Renaming, ReferenceTools, ToolboxSurface):
    """The toolbox of these tests: the two mixins under test, the reference tools and doubles for the overview and the batch module."""

    def __post_init__(self) -> None:
        """Set up the record of the doubles."""
        super().__post_init__()
        self.followed: list[list[tuple[str, str]]] = []
        self.told: list[tuple[list[str], bool]] = []

    def follow_up(self, units: list[tuple[str, str]]) -> str:
        """Record the units and answer with a line the tests can look for."""
        self.followed.append(units)
        return "FOLLOW " + ", ".join(q for _rel, q in units) if units else ""

    @staticmethod
    def changed_units(rel: str, before: str, after: str) -> list[tuple[str, str]]:
        """Return the changed and added units of a file (the real one, in the overview, also drops containers)."""
        changed, added, _removed = structure_diff(before, after)
        return [(rel, q) for q in [*changed, *added]]

    def _tell_servers(
        self,
        rels: list[str],
        *,
        created: bool = False,
        deleted: bool = False,
    ) -> None:
        """Record what the language servers would be told."""
        self.told.append((list(rels), created or deleted))


def make_box(
    root: Path,
    steps: tuple[str, ...] = FAST,
    *,
    hub: LspHub | None = None,
    mode: str = "normal",
) -> Box:
    """Return a toolbox over a project folder whose gate uses only the named adapters (in the order of the gate)."""
    gate = CodeGate.from_config(root, sys.executable, None, hub)
    gate.mode = mode
    gate.adapters = [a for a in gate.adapters if a.name in steps]
    index = Index(root)
    index.build()
    return Box(FileAccess(root), index, gate, python=sys.executable, lsp=hub)


def refusing_box(root: Path, rel: str, marker: str) -> Box:
    """Return a toolbox whose gate also refuses the file `rel` once it contains `marker`."""
    box = make_box(root)
    box.gate.adapters.append(Refusing(box.gate, rel, marker))
    return box


def snapshot(root: Path) -> dict[str, bytes]:
    """Return every file of the project by path (to see that a refused call wrote nothing)."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts and ".mypy_cache" not in p.parts
    }
