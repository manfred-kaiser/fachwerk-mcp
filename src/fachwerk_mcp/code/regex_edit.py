# Copyright 2026 Manfred Kaiser. Released under the MIT license.
r"""Replacement by a regular expression for `edit_file` and `replace_in_symbol` (C4).

The pattern follows Python's `re` (flags MULTILINE and DOTALL: `^` and `$` match at every line, `.` matches a newline, so `.*?` spans lines). The replacement
may use back references (`\\1`, `\\g<name>`); a literal backslash is written `\\\\`. Without `allow_multiple` the pattern must match exactly once.
"""

from __future__ import annotations

import re

#: longest pattern accepted (a longer one is nearly always a mistake)
MAX_PATTERN = 2000
#: most matches replaced in one call
MAX_MATCHES = 500
#: how many match lines an answer lists when a pattern matches too often
SHOWN_MATCHES = 5

#: `()` that is not escaped: an empty group, which matches nothing (almost always the parentheses of a call written as they are in the code)
EMPTY_GROUP = re.compile(r"(?<!\\)(?:\\\\)*\(\)")
TRUE_WORDS = frozenset({"true", "1", "yes"})
MODES = ("literal", "regex")


class RegexError(Exception):
    """A pattern or replacement that cannot be applied; the message is meant for the model."""


def wants_multiple(value: object) -> bool:
    """Return whether a field (`True` or a text like "true") asks for every match."""
    return value is True or (
        isinstance(value, str) and value.strip().lower() in TRUE_WORDS
    )


def check_mode(mode: str) -> str:
    """Return the normalized mode or raise `RegexError`."""
    wanted = (mode or "literal").strip().lower()
    if wanted not in MODES:
        msg = f'mode must be "literal" or "regex", not "{mode}". Nothing was written.'
        raise RegexError(msg)
    return wanted


def compile_pattern(pattern: str) -> re.Pattern[str]:
    """Return the compiled pattern (flags MULTILINE and DOTALL) or raise `RegexError` for an empty, too long or invalid one."""
    if not pattern:
        msg = "The pattern is empty. Nothing was written."
        raise RegexError(msg)
    if len(pattern) > MAX_PATTERN:
        msg = f"The pattern is too long ({len(pattern)} characters, at most {MAX_PATTERN}). Nothing was written."
        raise RegexError(msg)
    if EMPTY_GROUP.search(pattern):
        msg = "The pattern contains an empty group `()`, which matches nothing: the parentheses of a call are not matched, the text before them is. Write literal parentheses as `\\(\\)`. Nothing was written."
        raise RegexError(msg)
    try:
        return re.compile(pattern, re.MULTILINE | re.DOTALL)
    except re.error as error:
        msg = f"Invalid regular expression (Python re): {error}. Nothing was written."
        raise RegexError(msg) from None


def regex_matches(
    text: str, pattern: str, label: str, *, allow_multiple: bool
) -> list[re.Match[str]]:
    """Return the matches of `pattern` in `text`: exactly one, or at least one with `allow_multiple`; `RegexError` says what is wrong otherwise."""
    found = list(compile_pattern(pattern).finditer(text))
    if not found:
        msg = f"The pattern matches nowhere in {label}. Nothing was written. To check, search for a snippet with mode=literal or loosen the pattern."
        raise RegexError(msg)
    if any(item.start() == item.end() for item in found):
        msg = f"The pattern also matches an empty place in {label} (for example through `*` or `?` without an anchor). Nothing was written. Change the pattern so that it matches at least one character."
        raise RegexError(msg)
    if len(found) > MAX_MATCHES:
        msg = f"The pattern matches {len(found)} times in {label} (at most {MAX_MATCHES}). Nothing was written. Make the pattern more precise."
        raise RegexError(msg)
    if len(found) > 1 and not allow_multiple:
        rows = []
        for item in found[:SHOWN_MATCHES]:
            line = text.count("\n", 0, item.start()) + 1
            rows.append(
                f"Line {line}: {item.group(0).strip().splitlines()[0][:70] if item.group(0).strip() else ''}"
            )
        more = (
            f" (and {len(found) - SHOWN_MATCHES} more)"
            if len(found) > SHOWN_MATCHES
            else ""
        )
        msg = (
            f"The pattern matches {len(found)} times in {label}. Nothing was written. Match exactly one place or set allow_multiple=true:\n"
            + "\n".join(rows)
            + more
        )
        raise RegexError(msg)
    return found


def expand_all(found: list[re.Match[str]], replacement: str) -> list[str]:
    """Return the replacement text of every match (back references filled in) or raise `RegexError`."""
    pieces: list[str] = []
    for item in found:
        try:
            pieces.append(item.expand(replacement))
        except (re.error, IndexError) as error:
            msg = f"The replacement does not fit the pattern ({error}). Back references are \\1 or \\g<name>, a single backslash is written \\\\. Nothing was written."
            raise RegexError(msg) from None
    return pieces


def regex_replace(text: str, found: list[re.Match[str]], pieces: list[str]) -> str:
    """Return `text` with every match replaced by its piece."""
    out: list[str] = []
    last = 0
    for item, piece in zip(found, pieces, strict=True):
        out.append(text[last : item.start()])
        out.append(piece)
        last = item.end()
    out.append(text[last:])
    return "".join(out)


def match_lines(text: str, found: list[re.Match[str]]) -> list[int]:
    """Return the first line (1-based) of every match."""
    return [text.count("\n", 0, item.start()) + 1 for item in found]
