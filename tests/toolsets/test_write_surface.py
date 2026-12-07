# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The write tools in the new vocabulary (`target`, `old`, `new`, ...), end to end through the server."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from tests.toolsets.support import NEW_NET, PRICING, call, make_server

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs

TWINS = (
    "class First:\n    def run(self) -> int:\n        return 1\n\n\n"
    "class Second:\n    def run(self) -> int:\n        return 2\n"
)
PROPERTY = (
    "class Box:\n"
    "    @property\n"
    "    def size(self) -> int:\n"
    "        return 1\n"
    "\n"
    "    @size.setter\n"
    "    def size(self, value: int) -> None:\n"
    "        pass\n"
)


def pricing(shop: Path) -> str:
    return (shop / "shop" / "pricing.py").read_text(encoding="utf-8")


def project_files(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


DRY_RUNS = [
    (
        "code_replace_symbol",
        {"target": "shop/pricing.py:net", "new": NEW_NET},
        "+    return (gross * 100) // (100 + rate)",
    ),
    (
        "code_replace_in_symbol",
        {
            "target": "shop/pricing.py:vat",
            "old": "Return the VAT part.",
            "new": "Return the tax part.",
        },
        '+    """Return the tax part."""',
    ),
    (
        "code_add_code",
        {
            "target": "shop/pricing.py",
            "new": "def gross(price: int) -> int:\n    return price",
            "where": "end",
        },
        "+def gross(price: int) -> int:",
    ),
    (
        "code_edit_file",
        {
            "target": "shop/pricing.py",
            "old": "Return the net price.",
            "new": "Return the net amount.",
        },
        '+    """Return the net amount."""',
    ),
    (
        "code_write_file",
        {"target": "shop/fresh.py", "new": "VALUE = 1\n"},
        "shop/fresh.py would be created.",
    ),
    (
        "code_delete_symbol",
        {"target": "shop/pricing.py:vat", "force": True},
        "-def vat(gross: int, rate: int = 20) -> int:",
    ),
    (
        "code_delete_file",
        {"target": "tests/test_pricing.py"},
        "tests/test_pricing.py would be deleted.",
    ),
    (
        "code_rename_symbol",
        {"target": "shop/pricing.py:net", "new": "net_price"},
        "+def net_price(gross: int, rate: int = 20) -> int:",
    ),
    (
        "code_move_file",
        {"target": "tests/test_pricing.py", "new": "tests/test_prices.py"},
        "tests/test_pricing.py would be moved to tests/test_prices.py",
    ),
]
PATCH = (
    "diff --git a/shop/pricing.py b/shop/pricing.py\n"
    "--- a/shop/pricing.py\n"
    "+++ b/shop/pricing.py\n"
    "@@ -1,5 +1,5 @@\n"
    ' """Prices."""\n'
    " \n"
    " \n"
    " def net(gross: int, rate: int = 20) -> int:\n"
    '-    """Return the net price."""\n'
    '+    """Return the price without tax."""\n'
)
PLAIN_DRY_RUNS = [
    (
        "code_apply_changes",
        {
            "ops": json.dumps(
                [
                    {
                        "tool": "replace_in_symbol",
                        "target": "shop/pricing.py:vat",
                        "old": "Return the VAT part.",
                        "new": "Return the sales tax.",
                    }
                ]
            )
        },
        '+    """Return the sales tax."""',
    ),
    ("code_apply_patch", {"patch": PATCH}, '+    """Return the price without tax."""'),
]


@pytest.mark.anyio
async def test_the_tools_have_the_names_of_the_new_vocabulary(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    properties = tools["code_edit_file"].input_schema["properties"]
    assert list(properties) == [
        "target",
        "old",
        "new",
        "regex",
        "all_matches",
        "dry_run",
        "project",
    ]
    assert list(tools["code_replace_symbol"].input_schema["properties"]) == [
        "target",
        "new",
        "dry_run",
        "project",
    ]
    assert "ops" in tools["code_apply_changes"].input_schema["properties"]
    assert "changes" not in tools["code_apply_changes"].input_schema["properties"]


@pytest.mark.anyio
async def test_a_write_starts_with_the_line_that_says_what_the_target_was(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_replace_symbol", target="shop/pricing.py:net", new=NEW_NET
        )
    assert not failed, text
    lines = text.splitlines()
    assert lines[0] == "Target: shop/pricing.py:net (lines 4-6)"
    assert lines[1] == "shop/pricing.py written."
    assert "(gross * 100) // (100 + rate)" in pricing(shop)


@pytest.mark.anyio
async def test_a_name_that_is_unique_in_the_project_is_enough_as_target(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_replace_symbol", target="net", new=NEW_NET
        )
    assert not failed, text
    assert text.splitlines()[0].startswith("Target: shop/pricing.py:net ")


@pytest.mark.anyio
async def test_a_name_that_several_definitions_have_is_refused_with_the_matches(
    dirs: Dirs, shop: Path
) -> None:
    (shop / "shop" / "twins.py").write_text(TWINS, encoding="utf-8")
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "code_replace_symbol",
            target="run",
            new="def run(self) -> int:\n    return 9\n",
        )
    assert failed
    assert "Refused: run is ambiguous (2 matches)" in text
    assert text.splitlines()[-1] == (
        'Next: target="shop/twins.py:First.run" | "shop/twins.py:Second.run"'
    )
    assert (shop / "shop" / "twins.py").read_text(encoding="utf-8") == TWINS


@pytest.mark.anyio
async def test_the_twins_of_a_property_are_told_apart_by_their_number(
    dirs: Dirs, shop: Path
) -> None:
    (shop / "shop" / "box.py").write_text(PROPERTY, encoding="utf-8")
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_delete_symbol", target="shop/box.py:Box.size"
        )
        assert failed
        assert "Box.size#1 (line 2, @property)" in text
        assert "Box.size#2 (line 6, @size.setter)" in text
        failed, text = await call(
            client, "code_delete_symbol", target="shop/box.py:Box.size#2"
        )
    assert not failed, text
    assert "@size.setter" not in (shop / "shop" / "box.py").read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_a_target_of_the_wrong_kind_is_refused_and_nothing_is_written(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_replace_symbol", target="shop/pricing.py", new=NEW_NET
        )
    assert failed
    assert "needs a definition" in text
    assert pricing(shop) == PRICING


@pytest.mark.anyio
async def test_a_refusal_of_the_gate_names_the_target_too(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "code_replace_symbol",
            target="shop/pricing.py:net",
            new="def net(gross: int) -> int:\n    return gross +\n",
        )
    assert failed
    assert "Target: shop/pricing.py:net (lines 4-6)" in text
    assert "Nothing was written" in text
    assert pricing(shop) == PRICING


@pytest.mark.anyio
async def test_edit_and_replace_in_symbol_take_regex_and_all_matches(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "code_edit_file",
            target="shop/pricing.py",
            old=r"rate: int = (\d+)",
            new=r"rate: int = \1 + 1",
            regex=True,
            all_matches=True,
        )
        assert not failed, text
        failed, text = await call(
            client,
            "code_replace_in_symbol",
            target="shop/pricing.py:vat",
            old="Return the VAT part.",
            new="Return the tax part.",
        )
    assert not failed, text
    assert pricing(shop).count("rate: int = 20 + 1") == 2
    assert "Return the tax part." in pricing(shop)


@pytest.mark.anyio
async def test_a_file_is_created_changed_moved_and_deleted_by_target(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_write_file", target="shop/extra.py", new="VALUE = 1\n"
        )
        assert not failed, text
        assert text.splitlines()[0] == "Target: shop/extra.py (new file)"
        failed, text = await call(
            client,
            "code_add_code",
            target="shop/extra.py",
            new="def twice() -> int:\n    return VALUE * 2",
            where="end",
        )
        assert not failed, text
        failed, text = await call(
            client, "code_move_file", target="shop/extra.py", new="shop/moved.py"
        )
        assert not failed, text
        assert (shop / "shop" / "moved.py").is_file()
        assert not (shop / "shop" / "extra.py").exists()
        failed, text = await call(client, "code_delete_file", target="shop/moved.py")
        assert not failed, text
    assert not (shop / "shop" / "moved.py").exists()


@pytest.mark.anyio
async def test_add_code_creates_a_python_file_that_does_not_exist(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "code_add_code",
            target="shop/fresh.py",
            new="def f() -> int:\n    return 1",
        )
    assert not failed, text
    assert text.splitlines()[0] == "Target: shop/fresh.py (new file)"
    assert "def f()" in (shop / "shop" / "fresh.py").read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_a_definition_is_renamed_with_its_callers_and_by_name(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_rename_symbol", target="shop/pricing.py:net", new="net_price"
        )
    assert not failed, text
    assert text.splitlines()[0].startswith("Target: shop/pricing.py:net ")
    assert "def net_price(" in pricing(shop)
    assert "net_price(gross, rate)" in pricing(shop)


@pytest.mark.anyio
async def test_replace_in_files_takes_a_folder_as_scope_and_shows_a_preview(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "code_replace_in_files",
            scope="shop",
            old="Return the",
            new="Give the",
            dry_run=True,
        )
        assert not failed, text
        assert text.startswith("Preview, nothing was written")
        assert "Return the net price." in text
        assert pricing(shop) == PRICING
        failed, text = await call(
            client,
            "code_replace_in_files",
            scope="shop",
            old="Return the",
            new="Give the",
            expected=2,
        )
    assert not failed, text
    assert pricing(shop).count("Give the") == 2


@pytest.mark.anyio
async def test_several_changes_in_one_call_may_name_their_targets(
    dirs: Dirs, shop: Path
) -> None:
    ops = [
        {
            "tool": "replace_in_symbol",
            "target": "shop/pricing.py:vat",
            "old": "Return the VAT part.",
            "new": "Return the tax part.",
        },
        {
            "tool": "add_code",
            "target": "shop/pricing.py",
            "new": "def gross(price: int) -> int:\n    return price",
            "where": "end",
        },
    ]
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_apply_changes", ops=json.dumps(ops))
    assert not failed, text
    assert text.startswith("2 changes in 1 files applied")
    assert "Return the tax part." in pricing(shop)
    assert "def gross(price: int)" in pricing(shop)


@pytest.mark.anyio
async def test_a_change_in_a_batch_needs_a_definition_where_the_tool_names_one(
    dirs: Dirs, shop: Path
) -> None:
    ops = [{"tool": "replace_symbol", "target": "shop/pricing.py", "new": "x = 1"}]
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_apply_changes", ops=json.dumps(ops))
    assert failed
    assert "needs a definition as target" in text
    assert pricing(shop) == PRICING


@pytest.mark.anyio
async def test_a_change_is_taken_back(dirs: Dirs, shop: Path) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_replace_symbol", target="shop/pricing.py:net", new=NEW_NET
        )
        assert not failed, text
        failed, text = await call(client, "code_undo_changes")
    assert not failed, text
    assert pricing(shop) == PRICING


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments", "expected"), DRY_RUNS, ids=[case[0] for case in DRY_RUNS]
)
async def test_a_dry_run_shows_the_change_and_writes_nothing(
    dirs: Dirs,
    shop: Path,
    tool: str,
    arguments: dict[str, object],
    expected: str,
) -> None:
    before = project_files(shop)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, tool, dry_run=True, **arguments)
        assert not failed, text
        lines = text.splitlines()
        assert lines[0] == "Preview, nothing was written"
        assert lines[1].startswith("Target: ")
        assert expected in text
        assert project_files(shop) == before
        failed, undo = await call(client, "code_undo_changes")
        assert failed
        assert "There is nothing to undo" in undo
        failed, text = await call(client, tool, **arguments)
        assert not failed, text
        assert not text.startswith("Preview")
    assert project_files(shop) != before


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    PLAIN_DRY_RUNS,
    ids=[case[0] for case in PLAIN_DRY_RUNS],
)
async def test_a_dry_run_of_several_changes_shows_each_file_and_writes_nothing(
    dirs: Dirs,
    shop: Path,
    tool: str,
    arguments: dict[str, object],
    expected: str,
) -> None:
    before = project_files(shop)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, tool, dry_run=True, **arguments)
        assert not failed, text
        assert text.splitlines()[0] == "Preview, nothing was written"
        assert "shop/pricing.py would be changed." in text
        assert expected in text
        assert project_files(shop) == before
        failed, text = await call(client, tool, **arguments)
        assert not failed, text
    assert project_files(shop) != before


@pytest.mark.anyio
async def test_a_dry_run_of_an_undo_shows_what_would_be_put_back(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_replace_symbol", target="shop/pricing.py:net", new=NEW_NET
        )
        assert not failed, text
        changed = pricing(shop)
        failed, text = await call(client, "code_undo_changes", dry_run=True)
        assert not failed, text
        assert text.splitlines()[0] == "Preview, nothing was written"
        assert "shop/pricing.py would be put back." in text
        assert "+    return gross * 100 // (100 + rate)" in text
        assert pricing(shop) == changed
        failed, text = await call(client, "code_undo_changes")
        assert not failed, text
    assert pricing(shop) == PRICING


@pytest.mark.anyio
async def test_a_module_variable_and_a_class_field_are_deleted_by_target(
    dirs: Dirs, shop: Path
) -> None:
    source = "LIMIT = 3\nNAME = 'x'\n\n\nclass K:\n    field = 1\n    other = 2\n"
    (shop / "shop" / "consts.py").write_text(source, encoding="utf-8")
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_delete_symbol", target="shop/consts.py:LIMIT", force=True
        )
        assert not failed, text
        failed, text = await call(
            client, "code_delete_symbol", target="shop/consts.py:K.field", force=True
        )
        assert not failed, text
    written = (shop / "shop" / "consts.py").read_text(encoding="utf-8")
    assert "LIMIT" not in written
    assert "field" not in written
    assert "NAME = 'x'" in written
    assert "other = 2" in written


@pytest.mark.anyio
async def test_a_dry_run_is_refused_when_the_gate_would_refuse(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "code_replace_symbol",
            target="shop/pricing.py:net",
            new="def net(gross: int) -> int:\n    return gross +\n",
            dry_run=True,
        )
    assert failed
    assert "Target: shop/pricing.py:net (lines 4-6)" in text
    assert "not valid Python" in text
    assert pricing(shop) == PRICING


@pytest.mark.anyio
async def test_a_dry_run_that_changes_nothing_says_so(dirs: Dirs, shop: Path) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "code_edit_file",
            target="shop/pricing.py",
            old="Return the net price.",
            new="Return the net price.",
            dry_run=True,
        )
    assert not failed, text
    assert "No change: shop/pricing.py is already like this." in text


@pytest.mark.anyio
async def test_the_line_tools_take_the_vocabulary_and_a_preview_leaves_the_file(
    dirs: Dirs, shop: Path
) -> None:
    before = pricing(shop)
    async with Client(make_server(dirs, shop, line_tools=True)) as client:
        await call(client, "code_read", target="shop/pricing.py", view="source")
        failed, preview = await call(
            client,
            "code_replace_lines",
            target="shop/pricing.py",
            start_line=1,
            end_line=1,
            new='"""Prices of the shop."""',
            dry_run=True,
        )
        assert not failed, preview
        assert preview.startswith("Preview, nothing was written")
        assert pricing(shop) == before
        failed, text = await call(
            client,
            "code_replace_lines",
            target="shop/pricing.py",
            start_line=1,
            end_line=1,
            new='"""Prices of the shop."""',
        )
        assert not failed, text
        assert pricing(shop).startswith('"""Prices of the shop."""')
        await call(client, "code_read", target="shop/pricing.py", view="source")
        failed, text = await call(
            client,
            "code_insert_at_line",
            target="shop/pricing.py",
            line=2,
            new="# a note",
        )
        assert not failed, text
        assert pricing(shop).splitlines()[1] == "# a note"
        await call(client, "code_read", target="shop/pricing.py", view="source")
        failed, text = await call(
            client,
            "code_delete_lines",
            target="shop/pricing.py",
            start_line=2,
            end_line=2,
        )
        assert not failed, text
        assert "# a note" not in pricing(shop)
