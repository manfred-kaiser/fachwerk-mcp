# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The read tools (`code_read`, `code_find`, `code_grep`, `code_check`), end to end through the server."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from tests.toolsets.support import call, make_server

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs

ANIMALS = (
    "class Animal:\n    def speak(self) -> str:\n        return 'sound'\n\n\n"
    "class Dog(Animal):\n    def speak(self) -> str:\n        return 'woof'\n"
)
TWINS = (
    "class First:\n    def run(self) -> int:\n        return 1\n\n\n"
    "class Second:\n    def run(self) -> int:\n        return 2\n"
)


@pytest.fixture
def zoo(shop: Path) -> Path:
    (shop / "shop" / "animals.py").write_text(ANIMALS, encoding="utf-8")
    (shop / "shop" / "twins.py").write_text(TWINS, encoding="utf-8")
    return shop


@pytest.mark.anyio
async def test_read_takes_a_name_a_path_a_folder_and_lines(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        _, symbol = await call(client, "code_read", target="net")
        _, member = await call(client, "code_read", target="shop/pricing.py:vat")
        _, outline = await call(client, "code_read", target="shop/pricing.py")
        _, folder = await call(client, "code_read", target="shop")
        _, lines = await call(client, "code_read", target="shop/pricing.py:4-6")
    assert "def net(gross: int, rate: int = 20)" in symbol
    assert "def vat(" in member
    assert "net" in outline
    assert "def vat(" not in outline
    assert "pricing.py" in folder
    assert "def net(gross: int, rate: int = 20)" in lines


@pytest.mark.anyio
async def test_read_without_a_target_is_the_project_overview(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_read")
        _, named = await call(client, "code_read", view="overview")
    assert not failed
    assert "shop" in text
    assert named.splitlines()[0] == text.splitlines()[0]


@pytest.mark.anyio
async def test_read_with_a_view_changes_the_way_to_look(dirs: Dirs, zoo: Path) -> None:
    async with Client(make_server(dirs, zoo)) as client:
        _, refs = await call(
            client, "code_read", target="shop/pricing.py:net", view="refs"
        )
        _, impls = await call(
            client, "code_read", target="shop/animals.py:Animal", view="impls"
        )
        _, source = await call(
            client, "code_read", target="shop/pricing.py", view="source"
        )
    assert "vat" in refs
    assert "Dog" in impls
    assert "def net(" in source
    assert "def vat(" in source


@pytest.mark.anyio
async def test_read_lists_every_definition_of_a_name_and_names_a_wrong_view(
    dirs: Dirs, zoo: Path
) -> None:
    async with Client(make_server(dirs, zoo)) as client:
        _, both = await call(client, "code_read", target="run")
        failed, wrong = await call(client, "code_read", target="net", view="glance")
        refused, folder = await call(client, "code_read", target="shop", view="source")
        no_name, needs = await call(
            client, "code_read", target="shop/pricing.py", view="impls"
        )
    assert "First.run" in both
    assert "Second.run" in both
    assert failed
    assert "view" in wrong
    assert "auto" in wrong
    assert refused
    assert "folder" in folder
    assert no_name
    assert "definition" in needs


@pytest.mark.anyio
async def test_find_searches_names_by_kind_and_scope(dirs: Dirs, zoo: Path) -> None:
    async with Client(make_server(dirs, zoo)) as client:
        _, found = await call(client, "code_find", query="net")
        _, exact = await call(client, "code_find", query="net", exact=True)
        _, scoped = await call(client, "code_find", query="net", scope="tests")
        _, classes = await call(client, "code_find", query="a", kind="class")
        _, limited = await call(client, "code_find", query="s", limit=1)
    assert "shop/pricing.py" in found
    assert "shop/pricing.py" in exact
    assert "tests/test_pricing.py" in scoped
    assert "shop/pricing.py" not in scoped
    assert "Animal" in classes
    assert "net" not in classes
    assert len([row for row in limited.splitlines() if "shop/" in row]) <= 2


@pytest.mark.anyio
async def test_grep_searches_text_by_region(dirs: Dirs, zoo: Path) -> None:
    async with Client(make_server(dirs, zoo)) as client:
        _, anywhere = await call(client, "code_grep", query="sound")
        _, code = await call(client, "code_grep", query="sound", region="code")
        _, strings = await call(client, "code_grep", query="sound", region="strings")
        _, scoped = await call(client, "code_grep", query="net", scope="tests")
        failed, wrong = await call(client, "code_grep", query="net", region="comments")
    assert "shop/animals.py" in anywhere
    assert "shop/animals.py" not in code
    assert "shop/animals.py" in strings
    assert "tests/test_pricing.py" in scoped
    assert "shop/pricing.py" not in scoped
    assert failed
    assert "region" in wrong


@pytest.mark.anyio
async def test_check_takes_a_file_or_nothing_and_wants_a_language_server_for_types(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        _, one = await call(client, "code_check", target="shop/pricing.py")
        none_failed, changed = await call(client, "code_check")
        failed, types = await call(
            client, "code_check", target="shop/pricing.py", severity="warning"
        )
    assert "syntax ok" in one
    assert not none_failed
    assert changed
    assert not failed
    assert "language-server checks unavailable" in types


@pytest.mark.anyio
async def test_the_names_of_the_old_interface_still_work(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        _, read = await call(client, "code_read", symbol="net")
        _, found = await call(client, "code_find", name="net", substring=False)
        _, hits = await call(client, "code_grep", pattern="net", path="tests")
        _, code = await call(
            client, "code_grep", pattern="Return the net price", only_code=True
        )
        _, checked = await call(client, "code_check", path="shop/pricing.py")
    assert "def net(" in read
    assert "shop/pricing.py" in found
    assert "tests/test_pricing.py" in hits
    assert "shop/pricing.py" not in code
    assert "syntax ok" in checked
