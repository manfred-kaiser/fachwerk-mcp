# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The target of a tool: one grammar for a path, a symbol, a span of lines and a library.

```
target := path | path ":" symbol | path ":" line ["-" line] | symbol | "pkg:" module [":" symbol]
symbol := Name { "." Name } [ "#" n ]
```

`parse` only reads the text and answers what it says. Whether a bare word is a file, a folder or a symbol depends on the project, so `parse` returns the kind `bare` for it and the caller decides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from fachwerk_mcp.code.search import parse_pattern, parse_span

#: the kinds of a parsed target
EMPTY: Final = "empty"
BARE: Final = "bare"
PATH: Final = "path"
LINES: Final = "lines"
SYMBOL: Final = "symbol"
PACKAGE: Final = "package"

PACKAGE_PREFIX: Final = "pkg:"
#: a leading `./` marks a path whose name has a colon (`./a:b.py`); the colon is then part of the name
LITERAL_PREFIX: Final = "./"
#: the sentence that ends every refusal: what a target is
TARGET_HELP: Final = (
    "A target is a path, `path:Class.method`, `path:10-40` or `pkg:module`."
)


class SelectorError(ValueError):
    """The text is not a target; the message says what is wrong and what a target looks like."""


@dataclass(frozen=True)
class Selector:
    """What the text of a target says."""

    kind: str
    #: the text as it was given, without surrounding blanks
    text: str
    #: the file or folder (kinds `path`, `lines`, `symbol` with a file)
    path: str = ""
    #: the name path of a symbol (`("Article", "headline")`), also behind `pkg:`
    parts: tuple[str, ...] = ()
    #: the n-th of a name that is defined more than once, counted from 1 (0: none named)
    ordinal: int = 0
    #: the span of lines (kind `lines`): 0 is an open end
    first: int = 0
    last: int = 0
    #: the module of a library (kind `package`)
    module: str = ""

    @property
    def symbol(self) -> str:
        """Return the name path of the symbol with its ordinal (`Article.headline#2`), empty without a symbol."""
        name = ".".join(self.parts)
        return f"{name}#{self.ordinal}" if name and self.ordinal else name


def _symbol_of(text: str, whole: str) -> tuple[tuple[str, ...], int]:
    """Return the name parts and the ordinal of the text behind a colon; refuse an empty name."""
    pattern = parse_pattern(text)
    if not pattern.parts:
        msg = f"{whole!r} names no symbol behind the colon. {TARGET_HELP}"
        raise SelectorError(msg)
    return pattern.parts, pattern.ordinal


def _after_colon(path: str, rest: str, whole: str) -> Selector:
    """Return the target `path:rest`: a span of lines, one line, or a symbol."""
    if not rest:
        msg = f"{whole!r} has nothing behind the colon. {TARGET_HELP}"
        raise SelectorError(msg)
    if rest.isdigit():
        number = int(rest)
        return Selector(LINES, whole, path=path, first=number, last=number)
    span = parse_span(rest)
    if span is not None:
        return Selector(LINES, whole, path=path, first=span[0], last=span[1])
    parts, ordinal = _symbol_of(rest, whole)
    return Selector(SYMBOL, whole, path=path, parts=parts, ordinal=ordinal)


def parse(target: str) -> Selector:
    """Return what the text of a target says; `SelectorError` for a text that is none."""
    text = target.strip()
    if not text:
        return Selector(EMPTY, text)
    if text.startswith(LITERAL_PREFIX):
        return Selector(PATH, text, path=text[len(LITERAL_PREFIX) :])
    if text.startswith(PACKAGE_PREFIX):
        module, colon, rest = text[len(PACKAGE_PREFIX) :].partition(":")
        if not re.fullmatch(r"[A-Za-z_][\w.]*", module):
            msg = f"{text!r} does not name a module behind `pkg:`. {TARGET_HELP}"
            raise SelectorError(msg)
        parts, ordinal = _symbol_of(rest, text) if colon else ((), 0)
        return Selector(
            PACKAGE,
            text,
            parts=parts,
            ordinal=ordinal,
            module=module,
        )
    if ":" in text:
        path, _, rest = text.partition(":")
        if not path.strip():
            msg = f"{text!r} has no path before the colon. {TARGET_HELP}"
            raise SelectorError(msg)
        return _after_colon(path.strip(), rest.strip(), text)
    return Selector(BARE, text)
