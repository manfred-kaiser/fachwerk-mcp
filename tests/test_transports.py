# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The real transports: a stdio child process and an HTTP server with bearer tokens."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING

import httpx2
import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

from fachwerk_mcp.auth import TokenStore

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


#: tools a token of level read must neither see nor be able to call
WRITE_OR_RUN = {
    "code_write_file",
    "code_edit_file",
    "code_run_tests",
    "code_run_command",
}


def _environment(dirs: Dirs) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    env.update(
        XDG_CONFIG_HOME=str(dirs.config.parent),
        XDG_STATE_HOME=str(dirs.state.parent),
        XDG_CACHE_HOME=str(dirs.cache.parent),
    )
    return env


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.mark.anyio
async def test_stdio_uses_the_working_directory_as_the_project(
    dirs: Dirs, project: Path
) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fachwerk_mcp", "stdio"],
        cwd=project,
        env=_environment(dirs),
    )
    async with Client(stdio_client(params)) as client:
        overview = await client.call_tool("code_project_overview", {})
        read = await client.call_tool("code_read_file", {"path": "tests/test_demo.py"})
        secret = await client.call_tool("code_read_file", {"path": ".env"})
    assert "pyproject: demo" in overview.content[0].text  # type: ignore[union-attr]
    assert "def test_it" in read.content[0].text  # type: ignore[union-attr]
    assert secret.is_error
    assert "SECRET=1" not in secret.content[0].text  # type: ignore[union-attr]


@contextmanager
def _serving(dirs: Dirs, project: Path, port: int) -> Iterator[None]:
    process = subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-m",
            "fachwerk_mcp",
            "serve",
            "--root",
            str(project),
            "--port",
            str(port),
        ],
        env=_environment(dirs),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("the server did not come up")
        yield
    finally:
        process.terminate()
        process.wait(timeout=10)


@pytest.mark.anyio
async def test_http_needs_a_valid_token_and_honours_its_level(
    dirs: Dirs, project: Path
) -> None:
    store = TokenStore(dirs.token_file)
    reader = store.create("reader", "read")
    port = _free_port()
    url = f"http://127.0.0.1:{port}/mcp"
    with _serving(dirs, project, port):
        async with httpx2.AsyncClient() as plain:
            anonymous = await plain.post(
                url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            )
            assert anonymous.status_code == 401
        async with httpx2.AsyncClient(
            headers={"Authorization": "Bearer nonsense"}
        ) as wrong:
            assert (
                await wrong.post(
                    url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
                )
            ).status_code == 401
        async with (
            httpx2.AsyncClient(headers={"Authorization": f"Bearer {reader}"}) as http,
            Client(streamable_http_client(url, http_client=http)) as client,
        ):
            names = [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool(
                "code_read_file", {"path": "tests/test_demo.py"}
            )
            refused = await client.call_tool(
                "code_write_file", {"path": "new.py", "content": "X = 1\n"}
            )
        assert "code_project_overview" in names
        assert "code_read_file" in names
        assert not [n for n in names if n in WRITE_OR_RUN]
        assert "def test_it" in result.content[0].text  # type: ignore[union-attr]
        assert refused.is_error
        assert not (project / "new.py").exists()
        store.revoke("reader")
        async with httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {reader}"}
        ) as revoked:
            assert (
                await revoked.post(
                    url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
                )
            ).status_code == 401


@pytest.mark.anyio
async def test_http_refuses_a_foreign_host_header(dirs: Dirs, project: Path) -> None:
    token = TokenStore(dirs.token_file).create("t", "read")
    port = _free_port()
    with _serving(dirs, project, port):
        async with httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {token}", "Host": "evil.example"}
        ) as http:
            answer = await http.post(
                f"http://127.0.0.1:{port}/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
    assert answer.status_code in {400, 403, 421}
