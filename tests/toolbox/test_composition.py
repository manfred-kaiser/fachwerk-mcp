"""The composed `Toolbox`: every cross-topic stub has an owner, and the tool names are in the tables."""

from __future__ import annotations

import inspect

from fachwerk_mcp.code.toolbox import Toolbox
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface


def stub_names() -> list[str]:
    return [
        name
        for name, member in vars(ToolboxSurface).items()
        if callable(member) or isinstance(member, staticmethod)
        if not name.startswith("__")
    ]


def test_every_stub_of_the_surface_is_overridden_by_its_owner() -> None:
    orphans = [
        name
        for name in stub_names()
        if inspect.getattr_static(Toolbox, name)
        is inspect.getattr_static(ToolboxSurface, name)
    ]
    assert not orphans


def test_the_owner_named_in_the_docstring_defines_the_method() -> None:
    wrong = []
    for name in stub_names():
        doc = (
            inspect.getdoc(
                inspect.getattr_static(ToolboxSurface, name).__func__
                if isinstance(
                    inspect.getattr_static(ToolboxSurface, name), staticmethod
                )
                else inspect.getattr_static(ToolboxSurface, name)
            )
            or ""
        )
        if not doc.startswith("Owner: "):
            continue
        owner = doc.removeprefix("Owner: ").split(".")[0].removesuffix(".py")
        defined_in = None
        for klass in Toolbox.__mro__:
            if name in vars(klass) and klass is not ToolboxSurface:
                defined_in = klass.__module__.rsplit(".", 1)[-1]
                break
        if defined_in != owner:
            wrong.append((name, owner, defined_in))
    assert not wrong
