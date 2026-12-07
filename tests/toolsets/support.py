# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Helpers of the tests of the code tools: a small project, a server over it, and calls that return `(failed, text)`."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcp.types import TextContent

from fachwerk_mcp.lsp.hub import LspHub
from fachwerk_mcp.server import build_server
from fachwerk_mcp.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

    from mcp.client import Client
    from mcp.server.mcpserver import MCPServer
    from mcp.types import CallToolResult

    from fachwerk_mcp.state import AppState
    from fachwerk_mcp.storage.dirs import Dirs

PRICING = '''"""Prices."""


def net(gross: int, rate: int = 20) -> int:
    """Return the net price."""
    return gross * 100 // (100 + rate)


def vat(gross: int, rate: int = 20) -> int:
    """Return the VAT part."""
    return gross - net(gross, rate)
'''
TESTS = """from shop.pricing import net, vat


def test_net() -> None:
    assert net(120) == 100


def test_vat() -> None:
    assert vat(120) == 20
"""
SECRET = (
    "hunter2hunter2"  # noqa: S105  # nosec B105 - a made-up secret of a test project
)
FILES = {
    "pyproject.toml": (
        '[project]\nname = "shop"\nversion = "0.1"\n\n[tool.black]\nline-length = 88\n\n'
        '[tool.ruff]\nline-length = 88\n\n[tool.ruff.lint]\nselect = ["E", "F"]\n\n'
        "[tool.pytest.ini_options]\n"
    ),
    "shop/__init__.py": "",
    "shop/pricing.py": PRICING,
    "tests/__init__.py": "",
    "tests/test_pricing.py": TESTS,
    ".env": f"SECRET_TOKEN={SECRET}\n",
}


NEW_NET = 'def net(gross: int, rate: int = 20) -> int:\n    """Return the net price."""\n    return (gross * 100) // (100 + rate)\n'
BAD_NET = "def net(gross: int, rate: int = 20) -> int:\n    return gross +\n"


def make_project(parent: Path, name: str = "shop") -> Path:
    """Write the small project below `parent` and return its root."""
    root = parent / name
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / "ty.toml").write_text(
        '[rules]\nmissing-argument = "error"\n', encoding="utf-8"
    )
    return root


def make_server(
    dirs: Dirs,
    *roots: Path,
    hub: LspHub | None = None,
    level: str = "write",
    line_tools: bool = False,
) -> MCPServer[AppState]:
    """Return a server over the projects; without a hub, no language server is available."""
    return build_server(
        Settings(roots=tuple(roots), level=level, line_tools=line_tools),
        dirs,
        lsp_hub=hub if hub is not None else LspHub({}),
    )


def production_server(dirs: Dirs, *roots: Path) -> MCPServer[AppState]:
    """Return a server as `fachwerk-mcp stdio` builds it: the real language servers, started on demand, with the ty and the interpreter each project has."""
    return build_server(Settings(roots=tuple(roots), level="write"), dirs)


def text_of(result: CallToolResult) -> str:
    """Return the text of the first part of an answer (the tools of the server answer in plain text)."""
    part = result.content[0]
    if not isinstance(part, TextContent):
        msg = f"the answer is not text: {part!r}"
        raise TypeError(msg)
    return part.text


async def call(client: Client, tool: str, /, **arguments: object) -> tuple[bool, str]:
    """Call a tool and return (failed, text)."""
    result = await client.call_tool(tool, arguments)
    return result.is_error, text_of(result)


async def names(client: Client) -> list[str]:
    """Return the names of the tools the client sees."""
    return [tool.name for tool in (await client.list_tools()).tools]


async def replace_net(
    client: Client, source: str, *, project: str = ""
) -> tuple[bool, str]:
    """Replace the function `net` of the shop with `source` through the write tools; return (failed, text)."""
    return await call(
        client,
        "code_replace_symbol",
        path="shop/pricing.py",
        symbol="net",
        new_source=source,
        project=project,
    )


async def write_type_error_and_diagnose(client: Client, source: str) -> str:
    """Write `source` (a `net` with a type error) into the shop (a write only reports on it) and check that `code_check` with a severity finds exactly one."""
    failed, text = await replace_net(client, source)
    assert not failed, text
    assert "Checks: syntax ok" in text
    failed, text = await call(
        client, "code_check", target="shop/pricing.py", severity="warning"
    )
    assert not failed
    assert "1 error" in text
    return text
