# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The language-server tools against the real `ty`; skipped when it is not installed.

Run in a memory-limited scope: `systemd-run --user --scope -p MemoryMax=3G -p MemorySwapMax=0 pytest tests/toolbox/test_lsp_tools_real.py`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.lsp import config as lsp_config
from tests.lsp.support import real_hub
from tests.toolbox.support_lsp import make_box

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.toolbox.support_lsp import LspBox

needs_ty = pytest.mark.skipif(
    lsp_config.bundled("ty") is None,
    reason="ty is not installed next to the interpreter or on PATH",
)
# non-ASCII text before the names: the columns of the answers must still be columns of characters
FILES = {
    "pkg/__init__.py": "",
    "pkg/models.py": (
        "class Article:\n"
        "    def headline(self, width: int) -> str:\n"
        "        return 'x'[:width]\n"
    ),
    "pkg/use.py": (
        "from pkg.models import Article\n"
        "\n"
        "label = 'äö€😀'; item = Article()\n"
        "text = item.headline(3)\n"
    ),
    "pkg/bad.py": "def f() -> int:\n    return 'a'\n",
}


@pytest.fixture
def box(tmp_path: Path) -> Iterator[LspBox]:
    hub = real_hub()
    try:
        yield make_box(tmp_path, FILES, hub)
    finally:
        hub.close()


@needs_ty
def test_definition_references_hover_and_symbols(box: LspBox) -> None:
    found = box.lsp_definition("pkg/use.py", 3, "Article")
    assert found.startswith("pkg/models.py:1:7 class Article:")
    refs = box.lsp_references("pkg/models.py", 1, "Article")
    assert "pkg/use.py:1:" in refs
    assert "pkg/use.py:3:" in refs
    # the column after the non-ASCII text is a column of characters
    row = FILES["pkg/use.py"].split("\n")[2]
    assert f"pkg/use.py:3:{row.index('Article') + 1} {row}" in refs
    assert "width: int" in box.lsp_hover("pkg/use.py", 4, "headline")
    outline = box.lsp_symbols("pkg/models.py")
    assert "L1 Article" in outline
    assert "L2 headline" in outline


@needs_ty
def test_diagnostics_by_definition(box: LspBox) -> None:
    report = box.lsp_diagnostics("pkg/bad.py")
    assert "pkg/bad.py: 1 error" in report
    assert "f (lines 1-2): 1 error" in report
    assert "no errors or warnings" in box.lsp_diagnostics("pkg/models.py")


@needs_ty
def test_a_restart_keeps_the_answers_right(box: LspBox) -> None:
    box.lsp_hover("pkg/use.py", 4, "headline")
    assert "restarted. Before: running" in box.restart_language_server("python")
    assert "width: int" in box.lsp_hover("pkg/use.py", 4, "headline")
