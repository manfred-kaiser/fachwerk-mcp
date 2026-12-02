# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Version and layout of the package stay consistent."""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path

import pytest

import fachwerk_mcp

ROOT = Path(__file__).resolve().parent.parent
MODULES = (
    "server",
    "settings",
    "auth",
    "projects",
    "storage",
    "toolsets",
    "toolsets.code",
    "lsp",
    "sandbox",
    "resources",
    "clients",
)


def _project() -> dict[str, object]:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)["project"]  # type: ignore[no-any-return]


def test_version_matches_pyproject() -> None:
    assert fachwerk_mcp.__version__ == _project()["version"]


def test_protocol_comes_from_the_official_sdk() -> None:
    dependencies = _project()["dependencies"]
    assert isinstance(dependencies, list)
    assert [
        d for d in dependencies if d.startswith("mcp")
    ], "the MCP SDK is the only protocol implementation"


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name: str) -> None:
    assert importlib.import_module(f"fachwerk_mcp.{name}").__doc__
