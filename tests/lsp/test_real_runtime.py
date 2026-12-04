# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The real ty under signals: a stopped or killed server is told apart from a slow one, and the switching off ends by itself."""

from __future__ import annotations

import importlib.metadata
import os
import signal
import sys
import venv
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.lsp import client as freshness_client
from fachwerk_mcp.lsp.client import Cause, LspClient, LspUnavailableError
from fachwerk_mcp.lsp.config import project_server
from fachwerk_mcp.lsp.freshness import active_environment
from tests.lsp.support import small_limits, ty_program, wait_for

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

needs_ty = pytest.mark.skipif(
    ty_program() is None, reason="ty is not installed next to the interpreter"
)
QUERY = {"query": "x"}
SYMBOLS = "workspace/symbol"


@pytest.fixture
def client(tmp_path: Path) -> Iterator[LspClient]:
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "a.py").write_text("x = 1\n", encoding="utf-8")
    program = ty_program()
    assert program is not None
    made = LspClient(
        project_server(program, importlib.metadata.version("ty")),
        folder,
        limits=small_limits(
            request=0.5, start=20.0, probe=0.5, cooldown=1.0, registration=15.0
        ),
    )
    made.request(SYMBOLS, QUERY, timeout=20.0)
    yield made
    made.close(wait=1)


def group(client: LspClient) -> int:
    process = client.process
    assert process is not None
    assert process.proc is not None
    return process.proc.pid


@needs_ty
def test_a_stopped_ty_is_cancelled_and_not_counted_as_a_crash(
    client: LspClient,
) -> None:
    old = client.process
    assert old is not None
    os.killpg(group(client), signal.SIGSTOP)
    try:
        with pytest.raises(LspUnavailableError) as raised:
            client.request(SYMBOLS, QUERY)
    finally:
        os.killpg(group(client), signal.SIGCONT)
    assert raised.value.cause == Cause.TIMEOUT
    assert client.process is old, "one timeout does not stop ty"
    assert client.crash_count == 0
    assert not client.degraded
    assert not old._pending  # pylint: disable=protected-access
    client.request(SYMBOLS, QUERY, timeout=10.0)
    assert client.process is old, "the same ty answers again after SIGCONT"


@needs_ty
def test_a_ty_that_stays_stopped_is_replaced_without_a_crash(
    client: LspClient,
) -> None:
    old = client.process
    os.killpg(group(client), signal.SIGSTOP)
    for _ in range(2):
        with pytest.raises(LspUnavailableError) as raised:
            client.request(SYMBOLS, QUERY)
        assert raised.value.cause == Cause.TIMEOUT
    assert client.process is None
    assert client.crash_count == 0
    assert not client.degraded
    assert old is not None
    assert wait_for(lambda: not old.running)
    client.request(SYMBOLS, QUERY, timeout=20.0)
    assert client.process is not old


@needs_ty
def test_one_kill_is_a_crash_that_is_started_again_two_switch_off_and_the_cool_down_ends_it(
    client: LspClient,
) -> None:
    os.killpg(group(client), signal.SIGKILL)
    assert wait_for(lambda: client.crash_count == 1)
    assert not client.degraded
    client.request(SYMBOLS, QUERY, timeout=20.0)
    os.killpg(group(client), signal.SIGKILL)
    assert wait_for(lambda: client.degraded)
    with pytest.raises(LspUnavailableError) as off:
        client.request(SYMBOLS, QUERY)
    assert off.value.cause == Cause.SWITCHED_OFF
    assert wait_for(lambda: not client.degraded, seconds=5.0)
    client.request(SYMBOLS, QUERY, timeout=20.0)
    assert client.live


# -- the interpreter of the project as activeEnvironment -----------------------------------------------------


def make_venv(folder: Path) -> Path:
    """Make a virtual environment (without pip) outside every place ty looks, with the module `zz_probe_pkg` in it."""
    venv.create(folder, with_pip=False)
    found = list(folder.glob("lib/python*/site-packages"))
    assert found
    (found[0] / "zz_probe_pkg.py").write_text("VALUE = 1\n", encoding="utf-8")
    return folder


def unresolved(client: LspClient) -> list[str]:
    with client.document("a.py", "import zz_probe_pkg\n") as uri:
        items = client.diagnostics_of(uri)
    return [str(i.get("code")) for i in items if "zz_probe_pkg" in str(i)]


def make_project_client(tmp_path: Path, python: str) -> LspClient:
    folder = tmp_path / "proj"
    folder.mkdir(parents=True)
    (folder / "a.py").write_text("x = 1\n", encoding="utf-8")
    program = ty_program()
    assert program is not None
    return LspClient(
        project_server(program, importlib.metadata.version("ty")),
        folder,
        python=python,
        limits=small_limits(start=20.0, diagnostic=20.0, registration=15.0),
    )


def test_the_option_names_the_prefix_and_the_version_flat(tmp_path: Path) -> None:
    made = make_venv(tmp_path / "pv")
    option = active_environment(str(made / "bin" / "python"))
    assert option is not None
    active = option["pythonExtension"]["activeEnvironment"]
    assert active["executable"] == {"sysPrefix": str(made)}
    assert active["version"] == {
        "major": sys.version_info.major,
        "minor": sys.version_info.minor,
    }
    assert active_environment("/usr/bin/python3") is None
    assert active_environment("") is None


@needs_ty
def test_ty_finds_the_environment_of_the_project_through_the_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_env = make_venv(tmp_path / "project-venv")
    python = str(project_env / "bin" / "python")
    # without the option and without VIRTUAL_ENV ty looks at the interpreter it was started by
    plain = make_project_client(tmp_path / "one", python)
    monkeypatch.setattr(plain, "_environment", dict)
    monkeypatch.setattr(freshness_client, "active_environment", lambda _p: None)
    try:
        found = unresolved(plain)
        assert set(found) & {"import-not-found", "unresolved-import"}
    finally:
        plain.close(wait=1)
    monkeypatch.undo()
    named = make_project_client(tmp_path / "two", python)
    monkeypatch.setattr(named, "_environment", dict)
    try:
        found = unresolved(named)
        assert not found
    finally:
        named.close(wait=1)
