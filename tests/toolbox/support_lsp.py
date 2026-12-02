# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Fixtures of the language-server tool tests: a toolbox made of the mixins of the group over the scripted fake server."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox.files import FileAccess
from fachwerk_mcp.code.toolbox.lsp_tools import LspTools
from fachwerk_mcp.code.toolbox.notes import Notes
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.lsp.hub import LspHub


class LspBox(LspTools, Notes, ToolboxSurface):  # pylint: disable=abstract-method
    """The mixins of the group on the surface; the stubs of the other groups stay stubs."""


def make_box(
    root: Path,
    files: dict[str, str],
    hub: LspHub | None,
    *,
    cache_dir: Path | None = None,
) -> LspBox:
    """Write the files below `root`, index them and return a toolbox over them (`hub` None: no language server)."""
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    index = Index(root, cache_dir=cache_dir)
    index.build()
    return LspBox.create(FileAccess(root), index, python=sys.executable, lsp=hub)
