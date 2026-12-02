# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Writes a small TOML file: tables of text, numbers, booleans and lists of those (the standard library only reads TOML).

It serves the settings file of a project (`fachwerk_mcp.projectconfig.store`). Anything it cannot write is an error here, never a silent change of the value.
"""

from __future__ import annotations

import json
import re
from typing import Any

BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
#: characters a TOML basic string must escape although JSON leaves them alone
DELETE = "\x7f"


class UnsupportedValueError(TypeError):
    """A value has a type this writer does not write."""


def _text(value: str) -> str:
    """Return a TOML basic string (JSON escapes are valid TOML escapes when the text is not turned to ASCII)."""
    return json.dumps(value, ensure_ascii=False).replace(DELETE, "\\u007f")


def _key(name: str) -> str:
    """Return a key, quoted when it is not a bare key (a project path is one)."""
    return name if BARE_KEY.fullmatch(name) else _text(name)


def _value(value: object) -> str:
    """Return a value in TOML syntax."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    msg = f"cannot write a value of type {type(value).__name__}"
    raise UnsupportedValueError(msg)


def dumps(table: dict[str, Any], path: tuple[str, ...] = ()) -> str:
    """Return the table as TOML text: the plain values first, then each sub table under its own header."""
    lines = [
        f"{_key(key)} = {_value(value)}"
        for key, value in table.items()
        if not isinstance(value, dict)
    ]
    out = "\n".join(lines) + ("\n" if lines else "")
    for key, value in table.items():
        if isinstance(value, dict):
            here = (*path, key)
            out += f"\n[{'.'.join(_key(part) for part in here)}]\n"
            out += dumps(value, here)
    return out
