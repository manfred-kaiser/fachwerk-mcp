# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The toolbox of the code tools: one object per project whose public methods are the tools, split into topic modules (mixins on `ToolboxSurface`)."""

from __future__ import annotations

from fachwerk_mcp.code.toolbox.base import ToolboxBase
from fachwerk_mcp.code.toolbox.batch import Batch
from fachwerk_mcp.code.toolbox.deleting import Deleting
from fachwerk_mcp.code.toolbox.file_edits import FileEdits
from fachwerk_mcp.code.toolbox.files import FileAccess
from fachwerk_mcp.code.toolbox.git_tools import GitTools
from fachwerk_mcp.code.toolbox.helpers import ToolError
from fachwerk_mcp.code.toolbox.library_tools import LibraryTools
from fachwerk_mcp.code.toolbox.lsp_tools import LspTools
from fachwerk_mcp.code.toolbox.moving import Moving
from fachwerk_mcp.code.toolbox.notes import Notes
from fachwerk_mcp.code.toolbox.overview import OverviewTools
from fachwerk_mcp.code.toolbox.references import ReferenceTools
from fachwerk_mcp.code.toolbox.renaming import Renaming
from fachwerk_mcp.code.toolbox.running import Running
from fachwerk_mcp.code.toolbox.search_tools import SearchTools
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface
from fachwerk_mcp.code.toolbox.writing import Writing


class Toolbox(  # pylint: disable=too-many-ancestors
    OverviewTools,
    ReferenceTools,
    SearchTools,
    GitTools,
    Deleting,
    Moving,
    Running,
    LspTools,
    LibraryTools,
    Notes,
    Writing,
    Renaming,
    FileEdits,
    Batch,
    ToolboxSurface,
    ToolboxBase,
):
    """The tools of the set `code` for one project: every topic module owns its tools and overrides the stubs of `ToolboxSurface` that it owns."""


__all__ = ["FileAccess", "ToolError", "Toolbox"]
