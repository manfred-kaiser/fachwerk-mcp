# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The server does nothing without ty set up in the project: every tool but the information tools answers with the same message and changes nothing."""

from __future__ import annotations

import shutil
import sys
import venv
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp.code import ty_setup
from tests.toolsets.support import NEW_NET, call, make_server, production_server

if TYPE_CHECKING:
    from fachwerk_mcp.storage.dirs import Dirs

TY = shutil.which("ty", path=str(Path(sys.executable).parent))
pytestmark = pytest.mark.skipif(
    TY is None, reason="ty is not installed next to the interpreter"
)

BLOCKED = "fachwerk-mcp is not usable: ty is not set up for this project."
#: a call of every kind of tool (read, search, navigate, write, notes)
REFUSED_CALLS = [
    ("code_project_overview", {}),
    ("code_project_overview", {}),
    ("code_grep", {"pattern": "net"}),
    ("code_read_file", {"path": "shop/pricing.py"}),
    ("code_find_symbol", {"name": "net"}),
    ("code_check", {"path": "shop/pricing.py"}),
    ("code_check_changed", {}),
    ("code_check_changed", {}),
    ("code_lsp_hover", {"path": "shop/pricing.py", "line": 4, "symbol": "net"}),
    ("code_lsp_diagnostics", {"path": "shop/pricing.py"}),
    ("code_read_library_source", {"module": "json"}),
    (
        "code_replace_symbol",
        {"path": "shop/pricing.py", "symbol": "net", "new_source": NEW_NET},
    ),
    ("code_write_file", {"path": "shop/new.py", "content": "X = 1\n"}),
    ("fachwerk_info", {"topic": "start"}),
]
#: what keeps working: the tools that say what is missing, the manual, the settings
OPEN_CALLS = ["server_info", "setup_status", "config_get", "config_status"]


@pytest.fixture
def bare(shop: Path) -> Path:
    """Return the project in which ty is set up wrongly: a rule the gate needs is switched off."""
    (shop / "ty.toml").write_text(
        '[rules]\nmissing-argument = "ignore"\n', encoding="utf-8"
    )
    return shop


def files_of(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.mark.anyio
@pytest.mark.parametrize(("tool", "arguments"), REFUSED_CALLS)
async def test_every_tool_but_the_information_tools_refuses_without_the_configuration(
    bare: Path, dirs: Dirs, tool: str, arguments: dict[str, object]
) -> None:
    before = files_of(bare)
    async with Client(make_server(dirs, bare)) as client:
        failed, text = await call(client, tool, **arguments)
    assert failed
    assert BLOCKED in text
    assert "the rule for the missing argument is switched off" in text
    assert "How to fix it" in text
    assert "- rules: remove the `ignore`" in text
    assert len(text) < 1500
    assert text.endswith("`fachwerk_info` with the topic `setup`.")
    assert files_of(bare) == before


@pytest.mark.anyio
async def test_the_information_tools_work_and_say_what_is_missing(
    bare: Path, dirs: Dirs
) -> None:
    async with Client(make_server(dirs, bare)) as client:
        failed, info = await call(client, "server_info")
        assert not failed
        assert "ty: NOT SET UP" in info
        failed, status = await call(client, "setup_status")
        assert not failed
        assert status.startswith("ty is NOT set up")
        assert "ty configuration: ty.toml" in status
        assert "ty program: found, ty " in status
        assert "Requirements" not in status
        failed, manual = await call(client, "fachwerk_info", topic="setup")
        assert not failed
        assert "Requirements" in manual
        assert "setup" in (await call(client, "fachwerk_info"))[1]
        failed, config = await call(client, "config_get")
        assert not failed
        assert "Settings of project" in config
        failed, _ = await call(client, "config_status")
        assert not failed


@pytest.mark.anyio
async def test_after_the_setup_the_tools_work_and_setup_status_is_green(
    bare: Path, dirs: Dirs
) -> None:
    async with Client(make_server(dirs, bare)) as client:
        assert (await call(client, "code_project_overview"))[0]
        (bare / "ty.toml").write_text(
            '[rules]\nmissing-argument = "error"\n', encoding="utf-8"
        )
        failed, text = await call(client, "code_project_overview")
        assert not failed, text
        failed, status = await call(client, "setup_status")
        assert not failed
        assert status.startswith("ty is set up")
        assert "environment: found" in status
        assert "rules active: yes" in status
        _, info = await call(client, "server_info")
        assert "ty: set up (ty " in info
        assert ", project;" in info


@pytest.mark.anyio
async def test_a_rule_that_is_switched_off_keeps_the_blocker(
    bare: Path, dirs: Dirs
) -> None:
    (bare / "ty.toml").write_text(
        '[rules]\nmissing-argument = "ignore"\n', encoding="utf-8"
    )
    async with Client(make_server(dirs, bare)) as client:
        failed, text = await call(client, "code_project_overview")
        assert failed
        assert "the rule for the missing argument is switched off" in text


@pytest.mark.anyio
async def test_without_the_ty_program_the_searched_interpreter_is_named(
    shop: Path, dirs: Dirs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    venv = tmp_path / "venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").symlink_to(sys.executable)
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("FACHWERK_MCP_PYTHON", str(venv / "python"))
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setattr(ty_setup, "server_python", lambda: "")
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_grep", pattern="net")
    assert failed
    assert "the ty program was not found" in text
    assert str(venv / "python") in text
    assert "- no ty configuration" not in text


@pytest.mark.anyio
async def test_a_project_without_any_ty_configuration_works_at_once(
    shop: Path, dirs: Dirs
) -> None:
    (shop / "ty.toml").unlink()
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_project_overview")
        assert not failed, text
        failed, text = await call(
            client,
            "code_replace_symbol",
            symbol="net",
            path="shop/pricing.py",
            new_source=NEW_NET,
        )
        assert not failed, text
        failed, status = await call(client, "setup_status")
        assert not failed
        assert status.startswith("ty is set up")
        assert "ty configuration: none" in status
        _, info = await call(client, "server_info")
    assert "configuration none, ty defaults" in info


@pytest.mark.anyio
async def test_the_packages_of_the_project_are_known_to_the_ty_of_the_server(
    shop: Path, dirs: Dirs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project has its own environment without ty and an installed package: the ty of the server must see that package and still report one that does not exist."""
    (shop / "ty.toml").unlink()
    venv.create(tmp_path / "pvenv", with_pip=False)
    (site,) = (tmp_path / "pvenv" / "lib").glob("python*/site-packages")
    (site / "extpkg").mkdir()
    (site / "extpkg" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.setenv(
        "FACHWERK_MCP_PYTHON", str(tmp_path / "pvenv" / "bin" / "python")
    )
    async with Client(production_server(dirs, shop)) as client:
        failed, known = await call(
            client,
            "code_write_file",
            path="shop/uses_ext.py",
            content="import extpkg\n\nVALUE = extpkg.VALUE\n",
        )
        assert not failed, known
        failed, unknown = await call(
            client,
            "code_write_file",
            path="shop/uses_missing.py",
            content="import notinstalledpkg\n\nVALUE = notinstalledpkg.VALUE\n",
        )
    assert not failed, unknown
    assert "import-not-found" not in known
    assert "Cannot resolve imported module" not in known
    assert "Cannot resolve imported module `notinstalledpkg`" in unknown


@pytest.mark.anyio
async def test_a_ready_project_changes_the_files_as_before(
    shop: Path, dirs: Dirs
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "code_replace_symbol",
            symbol="net",
            path="shop/pricing.py",
            new_source=NEW_NET,
        )
    assert not failed, text
    assert "(gross * 100) // (100 + rate)" in (shop / "shop" / "pricing.py").read_text()


@pytest.mark.anyio
async def test_the_first_refused_call_is_full_the_next_ones_are_short(
    bare: Path, dirs: Dirs
) -> None:
    async with Client(make_server(dirs, bare)) as client:
        _, first = await call(client, "code_project_overview")
        _, second = await call(client, "code_grep", pattern="net")
        _, third = await call(client, "code_check_changed")
    assert "How to fix it" in first
    assert "How to fix it" not in second
    assert BLOCKED.split(":", maxsplit=1)[0] in second
    assert "missing: required rules" in second
    assert "`setup_status`" in second
    assert "`fachwerk_info`" in second
    assert len(second.split(": ", 1)[1]) < 300
    assert third.split(": ", 1)[1] == second.split(": ", 1)[1]


@pytest.mark.anyio
async def test_a_changed_state_is_a_first_call_again(bare: Path, dirs: Dirs) -> None:
    async with Client(make_server(dirs, bare)) as client:
        _, first = await call(client, "code_project_overview")
        _, short = await call(client, "code_project_overview")
        (bare / "ty.toml").write_text(
            '[rules]\ntoo-many-positional-arguments = "ignore"\n', encoding="utf-8"
        )
        _, changed = await call(client, "code_project_overview")
        _, again = await call(client, "code_project_overview")
        (bare / "ty.toml").write_text(
            '[rules]\nmissing-argument = "error"\n', encoding="utf-8"
        )
        ok, _ = await call(client, "code_project_overview")
        (bare / "ty.toml").write_text(
            '[rules]\nmissing-argument = "ignore"\n', encoding="utf-8"
        )
        _, after_recovery = await call(client, "code_project_overview")
    assert "How to fix it" in first
    assert "How to fix it" not in short
    assert "How to fix it" in changed
    assert "the rule for the too many arguments is switched off" in changed
    assert again == short
    assert not ok
    assert "How to fix it" in after_recovery
