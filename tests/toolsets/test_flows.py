# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The code tools end to end through the server: reading, changing through the write gate, refusals, secrets, projects that stay apart."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp.code import timing
from fachwerk_mcp.toolsets.code.runtime import refusal_text
from tests.toolsets.support import (
    BAD_NET,
    NEW_NET,
    PRICING,
    SECRET,
    call,
    make_project,
    make_server,
    replace_net,
)

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


def files_of(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize(
    ("kind", "message", "shown"),
    [
        ("refused", "No such file.", "Refused: No such file."),
        ("refused", "Refused: already.", "Refused: already."),
        ("error", "It broke.", "It broke."),
        ("timeout", "Too slow.", "Too slow."),
    ],
)
def test_only_a_refusal_gets_the_prefix_and_only_once(
    kind: str, message: str, shown: str
) -> None:
    assert refusal_text(kind, message) == shown


@pytest.mark.anyio
async def test_read_then_edit_then_check(dirs: Dirs, shop: Path) -> None:
    before = files_of(shop)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_read_symbol", symbol="shop/pricing.py:net"
        )
        assert not failed
        assert "return gross * 100 // (100 + rate)" in text
        failed, text = await replace_net(client, NEW_NET)
        assert not failed, text
        assert "shop/pricing.py written" in text
        assert "Checks: syntax ok" in text
        failed, text = await call(client, "code_check", path="shop/pricing.py")
        assert not failed
        assert "universal lint: 0 new findings" in text
        # nothing of the server's own (caches, state) lies in the project
        assert files_of(shop) == before
    assert "(gross * 100) // (100 + rate)" in (shop / "shop" / "pricing.py").read_text()


@pytest.mark.anyio
async def test_a_refusal_of_the_write_gate_is_an_error_and_changes_nothing(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await replace_net(client, BAD_NET)
    assert failed
    assert "Nothing was written" in text
    # the SDK puts `Error executing tool <name>: ` in front of the message of a failed tool
    assert text.split(": ", 1)[1].startswith("Refused: ")
    assert text.count("Refused: ") == 1
    assert (shop / "shop" / "pricing.py").read_text() == PRICING


@pytest.mark.anyio
async def test_a_call_that_is_not_refused_does_not_start_with_the_prefix(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_read_symbol", symbol="shop/pricing.py:net"
        )
    assert not failed
    assert not text.startswith("Refused: ")


@pytest.mark.anyio
async def test_apply_changes_writes_all_or_nothing(dirs: Dirs, shop: Path) -> None:
    good = {
        "tool": "code_replace_symbol",  # the prefix is accepted
        "path": "shop/pricing.py",
        "symbol": "net",
        "new_source": NEW_NET,
    }
    broken = {**good, "symbol": "vat", "new_source": BAD_NET.replace("net", "vat")}
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_apply_changes", changes=json.dumps([good, broken])
        )
        assert failed
        assert "Nothing was written" in text
        assert (shop / "shop" / "pricing.py").read_text() == PRICING
        failed, text = await call(
            client, "code_apply_changes", changes=json.dumps([good])
        )
        assert not failed, text
    assert "(gross * 100) // (100 + rate)" in (shop / "shop" / "pricing.py").read_text()


@pytest.mark.anyio
async def test_a_tool_error_comes_back_as_an_error_result(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_read_symbol", symbol="no_such_thing")
        also_failed, _ = await call(client, "code_read_symbol", symbol=5)
        _, status = await call(client, "code_check_changed")
    assert failed
    assert "No definition named no_such_thing" in text
    assert "Traceback" not in text
    assert also_failed
    assert "Traceback" not in status


@pytest.mark.anyio
async def test_paths_outside_the_project_are_refused(
    dirs: Dirs, shop: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("not yours\n")
    async with Client(make_server(dirs, shop)) as client:
        results = [
            await call(client, "code_read_file", path="../../outside.txt"),
            await call(client, "code_read_file", path=str(outside)),
            await call(
                client, "code_write_file", path="../escape.py", content="x = 1\n"
            ),
            await call(client, "code_outline", path="../.."),
            await call(client, "code_read_file", path=".git/config"),
            await call(client, "code_project_overview", project="/etc"),
        ]
    assert all(failed for failed, _ in results), results
    assert not (tmp_path / "projects" / "escape.py").exists()
    assert "not yours" not in "".join(text for _, text in results)


@pytest.mark.anyio
async def test_a_link_out_of_the_project_is_not_followed(
    dirs: Dirs, shop: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("not yours\n")
    (shop / "link.txt").symlink_to(outside)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_read_file", path="link.txt")
    assert failed
    assert "not yours" not in text


@pytest.mark.anyio
async def test_secrets_are_never_returned(dirs: Dirs, shop: Path) -> None:
    (shop / "keys").mkdir()
    (shop / "keys" / "deploy.pem").write_text(f"-----BEGIN KEY-----\n{SECRET}\n")
    async with Client(make_server(dirs, shop)) as client:
        answers = [
            await call(client, "code_read_file", path=".env"),
            await call(client, "code_grep", pattern="SECRET_TOKEN", glob="*"),
            await call(client, "code_grep", pattern="hunter2", glob="*"),
            await call(client, "code_find_strings", pattern="SECRET"),
            await call(client, "code_outline", path="."),
            await call(client, "code_read_file", path="keys/deploy.pem"),
            await call(
                client, "code_edit_file", path=".env", old_string="1", new_string="2"
            ),
            await call(client, "code_write_file", path=".env", content="x"),
            await call(client, "code_check_changed"),
            await call(client, "server_info"),
            await call(client, "fachwerk_info", topic="start"),
        ]
    assert SECRET not in "\n".join(text for _, text in answers)
    assert (shop / ".env").read_text() == f"SECRET_TOKEN={SECRET}\n"
    reading, editing, writing = answers[0], answers[6], answers[7]
    assert reading[0]
    assert editing[0]
    assert writing[0]


@pytest.mark.anyio
async def test_two_projects_do_not_see_each_other(dirs: Dirs, tmp_path: Path) -> None:
    first = make_project(tmp_path / "one")
    second = make_project(tmp_path / "two")
    (first / "shop" / "only_here.py").write_text(
        '"""Only in the first."""\n\nVALUE = 1\n'
    )
    async with Client(make_server(dirs, first, second)) as client:
        failed, text = await call(client, "code_project_overview")
        assert failed
        assert "name one with `project`" in text
        failed, text = await call(
            client, "code_find_symbol", name="VALUE", project="shop"
        )
        assert failed  # the name `shop` is ambiguous: both folders are called so
        assert "ambiguous" in text
        failed, text = await call(
            client, "code_find_symbol", name="VALUE", project=str(first)
        )
        assert not failed
        assert "only_here.py" in text
        failed, text = await call(
            client, "code_find_symbol", name="VALUE", project=str(second)
        )
        assert "only_here.py" not in text
        # a change and its undo history belong to the project
        failed, _ = await replace_net(client, NEW_NET, project=str(first))
        assert not failed
        failed, text = await call(client, "code_undo_changes", project=str(second))
        assert failed
        assert (
            "(gross * 100) // (100 + rate)"
            in (first / "shop" / "pricing.py").read_text()
        )
        assert (second / "shop" / "pricing.py").read_text() == PRICING
        failed, _ = await call(client, "code_undo_changes", project=str(first))
        assert not failed
    assert (first / "shop" / "pricing.py").read_text() == PRICING


@pytest.mark.anyio
async def test_the_same_project_keeps_one_toolbox_per_caller_and_state_between_calls(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        await call(client, "code_read_file", path="shop/pricing.py")
        failed, _ = await replace_net(client, NEW_NET)
        assert not failed
        # the undo history of the call before is still there
        failed, text = await call(client, "code_undo_changes")
        assert not failed, text
    assert (shop / "shop" / "pricing.py").read_text() == PRICING


@pytest.mark.anyio
async def test_a_change_from_outside_is_seen_by_the_next_call(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_find_symbol", name="refund")
        assert "No definition matches refund" in text
        (shop / "shop" / "pricing.py").write_text(
            PRICING + "\n\ndef refund(gross: int) -> int:\n    return gross\n"
        )
        failed, text = await call(client, "code_find_symbol", name="refund")
        assert not failed
        assert "refund" in text


@pytest.mark.anyio
async def test_a_write_names_the_time_of_its_steps_and_the_log_keeps_them(
    dirs: Dirs, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(timing, "LINE_SECONDS", 0.0)
    monkeypatch.setattr(timing, "SHOWN_SECONDS", 0.0)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await replace_net(client, NEW_NET)
        assert not failed, text
        changes = json.dumps(
            [
                {
                    "tool": "replace_in_symbol",
                    "path": "shop/pricing.py",
                    "symbol": "vat",
                    "old_string": "Return the VAT part.",
                    "new_string": "Return the tax part.",
                }
            ]
        )
        failed_batch, batch = await call(client, "code_apply_changes", changes=changes)
        assert not failed_batch, batch
    lines = text.splitlines()
    assert lines[0].startswith("Target: shop/pricing.py:net (lines ")
    assert lines[1] == "shop/pricing.py written."
    assert lines[2].startswith("Checks:")
    assert lines[3].startswith("Time: ")
    assert batch.splitlines()[-1].startswith("Time: ")
    rows = [
        json.loads(row)
        for row in (dirs.state / "mcp-calls.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert "rest" in rows[0]["steps"]


@pytest.mark.anyio
async def test_apply_changes_takes_a_list_and_explains_a_wrong_value(
    dirs: Dirs, shop: Path
) -> None:
    change = {
        "tool": "replace_symbol",
        "path": "shop/pricing.py",
        "symbol": "net",
        "new_source": NEW_NET,
    }
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_apply_changes", changes=[change])
        assert not failed, text
        wrong_values: list[object] = [5, {"tool": "x"}, "not json", []]
        for wrong in wrong_values:
            failed, text = await call(client, "code_apply_changes", changes=wrong)
            assert failed
            assert "validation error" not in text
            assert '"tool": "replace_symbol"' in text
