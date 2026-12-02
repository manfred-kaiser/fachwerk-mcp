# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Helpers of the tests of the code tools: a small project, a server over it, and calls that return `(failed, text)`."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.lsp.hub import LspHub
from fachwerk_mcp.server import build_server
from fachwerk_mcp.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

    from mcp.client import Client
    from mcp.server.mcpserver import MCPServer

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
    return root


def make_server(
    dirs: Dirs,
    *roots: Path,
    hub: LspHub | None = None,
    level: str = "run",
    line_tools: bool = False,
) -> MCPServer[AppState]:
    """Return a server over the projects; without a hub, no language server is available.

    These tests are about the tools and their plumbing on a toy project (`shop`), not about the strict recommended chain (pylint would call the unused argument of
    the replacement in the tests of the edit tools a finding). So the gate runs the tools the project itself names, with its settings: the user configuration
    of the test pins the profile `project` unless a test wrote its own file.
    """
    if not dirs.config_file.exists():
        dirs.config.mkdir(parents=True, exist_ok=True)
        dirs.config_file.write_text(
            '[code_gate]\nprofile = "project"\nchosen = true\n', encoding="utf-8"
        )
    return build_server(
        Settings(roots=tuple(roots), level=level, line_tools=line_tools),
        dirs,
        lsp_hub=hub if hub is not None else LspHub({}),
    )


async def call(client: Client, tool: str, /, **arguments: object) -> tuple[bool, str]:
    """Call a tool and return (failed, text)."""
    result = await client.call_tool(tool, arguments)
    return result.is_error, result.content[0].text  # type: ignore[union-attr]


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
