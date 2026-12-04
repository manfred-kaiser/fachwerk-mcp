# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Helpers for the tests of the client, the hub, the operations and the tools that use language servers: the scripted fake server, small limits and hubs."""

from __future__ import annotations

import importlib.metadata
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.lsp.client import Limits, LspClient
from fachwerk_mcp.lsp.config import (
    SOURCE_BUNDLED,
    SOURCE_USER,
    LspConfig,
    project_server,
)
from fachwerk_mcp.lsp.config import load as lsp_load
from fachwerk_mcp.lsp.hub import LspHub

if TYPE_CHECKING:
    from collections.abc import Callable

FAKE = str(Path(__file__).parent.parent / "fixtures" / "fake_ty_server.py")
WAIT_SECONDS = 5.0


def fake_config(
    name: str = "ty",
    role: str = "types",
    source: str = "user",
    **env: str,
) -> LspConfig:
    """Return the configuration of the scripted fake server (`env` are its `FAKE_*` variables)."""
    return LspConfig(
        name=name,
        command=(sys.executable, FAKE),
        role=role,
        source=source,
        env=dict(env),
    )


def small_limits(**changes: float) -> Limits:
    """Return limits that make failures quick."""
    limits = Limits(
        request=5.0, start=10.0, diagnostic=5.0, registration=2.0, cold_factor=1
    )
    for key, value in changes.items():
        setattr(limits, key, value)
    return limits


def fake_configs(**env: str) -> dict[str, LspConfig]:
    """Return the two servers of the package as scripted fake servers (`env` are their `FAKE_*` variables)."""
    return {
        "ty": fake_config("ty", "types", source=SOURCE_BUNDLED, **env),
        "ruff": fake_config("ruff", "lint", source=SOURCE_BUNDLED, **env),
    }


def make_hub(configs: dict[str, LspConfig] | None = None, /, **env: str) -> LspHub:
    """Return a hub over the fake servers (no idle timer that could fire during a test)."""
    return LspHub(
        configs if configs is not None else fake_configs(**env),
        limits=small_limits(),
        python_for=lambda _root: "",
        tick_seconds=3600,
    )


def missing_server_hub(python_for: Callable[[Path], str] | None = None) -> LspHub:
    """Return a hub whose only server, `ty`, is a program that does not exist."""
    config = LspConfig(
        name="ty",
        command=("/nonexistent/ty-for-the-test",),
        role="types",
        source=SOURCE_USER,
    )
    return LspHub(
        {"ty": config},
        limits=small_limits(),
        python_for=python_for or (lambda _root: ""),
        tick_seconds=3600,
    )


def ty_program() -> str | None:
    """Return the ty of the environment that runs the tests (the one a project would have set up), None when there is none."""
    return shutil.which("ty", path=str(Path(sys.executable).parent))


def real_hub(python_for: Callable[[Path], str] | None = None) -> LspHub:
    """Return a hub over the real servers (the ruff of the package, the ty of this environment as the project's own) with the longer limits they need (no idle timer that could fire during a test)."""
    configs = lsp_load()
    program = ty_program()
    if program is not None:
        configs["ty"] = project_server(program, importlib.metadata.version("ty"))
    return LspHub(
        configs,
        limits=small_limits(
            request=30.0, start=30.0, diagnostic=30.0, registration=15.0
        ),
        python_for=python_for or (lambda _root: ""),
        tick_seconds=3600,
    )


def make_client(
    root: Path, *, limits: Limits | None = None, python: str = "", **env: str
) -> LspClient:
    """Return a client of the fake server for a project folder."""
    return LspClient(
        fake_config(**env), root, limits=limits or small_limits(), python=python
    )


def wait_for(condition: Callable[[], bool], seconds: float = WAIT_SECONDS) -> bool:
    """Wait until a condition holds (polling); return whether it did."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def read_log(path: Path) -> list[dict[str, Any]]:
    """Return the messages the fake server logged (empty when nothing was logged)."""
    if not path.is_file():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line
    ]


def methods(path: Path) -> list[str]:
    """Return the methods of the logged messages."""
    return [str(m["method"]) for m in read_log(path)]


def git(folder: Path, *arguments: str) -> None:
    """Run git in a folder with a fixed identity and no user configuration (test repositories and worktrees)."""
    subprocess.run(  # noqa: S603  # nosec B603
        [
            "git",
            "-C",
            str(folder),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            *arguments,
        ],
        check=True,
        capture_output=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "HOME": str(folder),
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    )
