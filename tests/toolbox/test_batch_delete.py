# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`delete_symbol` as a change of `apply_changes`: the same refusal as the single tool, but the uses a call removes itself do not hold it back."""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox import FileAccess, Toolbox, ToolError
from tests.toolbox.support_writing import build_project, snapshot

if TYPE_CHECKING:
    from pathlib import Path

DELETE = {
    "tool": "delete_symbol",
    "path": "pkg/services.py",
    "symbol": "published_titles",
}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return build_project(tmp_path / "shop")


@pytest.fixture
def box(root: Path) -> Toolbox:
    index = Index(root)
    index.build()
    return Toolbox(
        FileAccess(root),
        index,
        CodeGate.from_config(root, None),
        python=sys.executable,
    )


def test_a_definition_that_is_still_used_is_refused_with_its_uses(
    box: Toolbox, root: Path
) -> None:
    before = snapshot(root)
    with pytest.raises(ToolError) as caught:
        box.apply_changes(json.dumps([DELETE]))
    message = str(caught.value)
    assert "Change 1 of 1 (delete_symbol published_titles) refused" in message
    assert "published_titles is still used in" in message
    assert "pkg/views.py" in message
    assert "all files are unchanged" in message
    assert snapshot(root) == before


def test_the_uses_a_call_removes_itself_do_not_hold_the_deletion_back(
    box: Toolbox, root: Path
) -> None:
    changes = [
        {
            "tool": "edit_file",
            "path": "pkg/views.py",
            "old_string": "from pkg.services import published_titles, slugify_title",
            "new_string": "from pkg.services import slugify_title",
        },
        {
            "tool": "replace_in_symbol",
            "path": "pkg/views.py",
            "symbol": "list_view",
            "old_string": "published_titles(rows)",
            "new_string": "[str(row) for row in rows]",
        },
        DELETE,
    ]
    answer = box.apply_changes(json.dumps(changes))
    assert answer.startswith("3 changes in 2 files applied"), answer
    assert "def published_titles" not in (root / "pkg/services.py").read_text("utf-8")
    assert "[str(row) for row in rows]" in (root / "pkg/views.py").read_text("utf-8")


def test_a_name_that_is_not_in_the_file_is_refused_and_nothing_is_written(
    box: Toolbox, root: Path
) -> None:
    before = snapshot(root)
    missing = {**DELETE, "symbol": "nothing_of_that_name"}
    with pytest.raises(
        ToolError, match=r"nothing_of_that_name not found in pkg/services.py"
    ):
        box.apply_changes(json.dumps([missing]))
    assert snapshot(root) == before
