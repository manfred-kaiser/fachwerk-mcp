# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The ty advice of a write that touches several files is made on the state after the whole change, with the real ty."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from tests.lsp.support import real_hub
from tests.toolsets.support import call, make_server

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fachwerk_mcp.lsp.hub import LspHub
    from fachwerk_mcp.storage.dirs import Dirs

TY = shutil.which("ty", path=str(Path(sys.executable).parent))
pytestmark = pytest.mark.skipif(
    TY is None, reason="ty is not installed next to the interpreter"
)
TY_TOML = (
    '[rules]\nall = "ignore"\nmissing-attribute = "error"\n'
    'missing-module-member = "error"\nmissing-argument = "error"\n'
    'too-many-positional-arguments = "error"\nimport-not-found = "error"\n'
    'unknown-argument = "error"\n'
)


@pytest.fixture
def pkg(tmp_path: Path) -> Path:
    root = tmp_path / "work" / "pkg_project"
    (root / "shop").mkdir(parents=True)
    (root / "shop" / "__init__.py").write_text("", encoding="utf-8")
    (root / "shop" / "core.py").write_text(
        "def old_name(a: int) -> int:\n    return a\n", encoding="utf-8"
    )
    (root / "shop" / "use.py").write_text(
        "from shop.core import old_name\n\n\ndef run() -> int:\n    return old_name(1)\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        '[project]\nname = "pkgp"\nrequires-python = ">=3.11"\n', encoding="utf-8"
    )
    (root / "ty.toml").write_text(TY_TOML, encoding="utf-8")
    return root


@pytest.fixture
def hub() -> Iterator[LspHub]:
    made = real_hub()
    try:
        yield made
    finally:
        made.close()


@pytest.fixture(autouse=True)
def _interpreter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACHWERK_MCP_PYTHON", sys.executable)


@pytest.mark.anyio
async def test_a_module_created_in_the_bundle_is_known_to_its_importer(
    dirs: Dirs, pkg: Path, hub: LspHub
) -> None:
    changes = [
        {
            "tool": "write_file",
            "path": "shop/helper.py",
            "content": "def fmt(value: int) -> str:\n    return str(value)\n",
        },
        {
            "tool": "write_file",
            "path": "shop/caller.py",
            "content": "from shop.helper import fmt\n\nTEXT = fmt(1, 2)\n",
        },
    ]
    async with Client(make_server(dirs, pkg, hub=hub)) as client:
        failed, text = await call(
            client, "code_apply_changes", changes=json.dumps(changes)
        )
    assert not failed, text
    assert "import-not-found" not in text
    assert "too-many-positional-arguments" in text


@pytest.mark.anyio
async def test_a_rename_gives_no_member_hint_in_the_renamed_files(
    dirs: Dirs, pkg: Path, hub: LspHub
) -> None:
    async with Client(make_server(dirs, pkg, hub=hub)) as client:
        failed, text = await call(
            client,
            "code_rename_symbol",
            path="shop/core.py",
            old_name="old_name",
            new_name="new_name",
        )
    assert not failed, text
    assert "has no member" not in text
    assert "missing-module-member" not in text
    assert "new_name" in (pkg / "shop" / "use.py").read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_a_wrong_keyword_argument_is_advice_in_the_write_path(
    dirs: Dirs, pkg: Path, hub: LspHub
) -> None:
    async with Client(make_server(dirs, pkg, hub=hub)) as client:
        failed, text = await call(
            client,
            "code_replace_symbol",
            path="shop/use.py",
            symbol="run",
            new_source="def run() -> int:\n    return old_name(1, nope=2)\n",
        )
    assert not failed, text
    assert "unknown-argument" in text


@pytest.mark.anyio
async def test_a_blocked_bundle_leaves_no_staged_file_behind(
    dirs: Dirs, pkg: Path, hub: LspHub
) -> None:
    changes = [
        {"tool": "write_file", "path": "shop/fresh/helper.py", "content": "X = 1\n"},
        {
            "tool": "write_file",
            "path": "shop/caller.py",
            "content": "import yaml\n\nDATA = yaml.load('a: 1')\n",
        },
    ]
    async with Client(make_server(dirs, pkg, hub=hub)) as client:
        failed, text = await call(
            client, "code_apply_changes", changes=json.dumps(changes)
        )
    assert failed
    assert "Nothing was written" in text
    assert not (pkg / "shop" / "fresh").exists()
    assert not (pkg / "shop" / "caller.py").exists()


@pytest.mark.anyio
async def test_a_wrong_keyword_argument_in_a_new_file_is_advice(
    dirs: Dirs, pkg: Path, hub: LspHub
) -> None:
    async with Client(make_server(dirs, pkg, hub=hub)) as client:
        failed, text = await call(
            client,
            "code_write_file",
            path="shop/fresh.py",
            content="from shop.core import old_name\n\nX = old_name(1, foo=1)\n",
        )
    assert not failed, text
    assert "unknown-argument" in text


@pytest.mark.anyio
async def test_a_rename_names_the_calls_on_untyped_receivers_it_left_alone(
    dirs: Dirs, pkg: Path, hub: LspHub
) -> None:
    (pkg / "shop" / "models.py").write_text(
        "class Item:\n    def children(self) -> list[int]:\n        return []\n\n\n"
        "class Group:\n    def children(self) -> list[int]:\n        return [1]\n\n\n"
        "def typed() -> list[int]:\n    return Item().children()\n",
        encoding="utf-8",
    )
    (pkg / "shop" / "views.py").write_text(
        "def untyped(thing):\n    return thing.children()\n", encoding="utf-8"
    )
    async with Client(make_server(dirs, pkg, hub=hub)) as client:
        failed, text = await call(
            client,
            "code_rename_symbol",
            old_name="Item.children",
            new_name="contained",
            path="shop",
        )
    assert not failed, text
    assert "Item().contained()" in (pkg / "shop" / "models.py").read_text(
        encoding="utf-8"
    )
    assert "Not renamed" in text
    assert "shop/views.py:2" in text
    assert "thing.children()" in (pkg / "shop" / "views.py").read_text(encoding="utf-8")
