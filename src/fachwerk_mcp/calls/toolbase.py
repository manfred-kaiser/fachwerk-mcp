# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Shared parts of the tool answers: the failure type, the text block, scrubbing of messages and the cut of long answers.

Schemas and the coercion of arguments belong to the MCP SDK; only what the SDK does not do is kept here.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

#: Answers longer than this (characters of text) are cut; the note at the end names the follow-up call. About 13,000 tokens: well below the
#: limits of the common clients (Claude Code warns at 10,000 and stops at 25,000 tokens per tool result). `FACHWERK_MCP_MAX_CHARS` changes it.
DEFAULT_MAX_CHARS = 40_000
MIN_MAX_CHARS = 2_000
MAX_MAX_CHARS = 200_000

#: Description for the `offset` argument of a tool whose answer can be long (to read on after a cut).
OFFSET_DESCRIPTION = "Only after a shortened answer: character offset from the note at the end; the rest is delivered from there."

Block = dict[str, Any]

_PATH = re.compile(
    r"[A-Za-z]:\\[^\s\"'<>|]+|/(?:home|Users|tmp|var|opt|usr|etc|root|mnt|srv|private|run|media|nix|snap)/[^\s\"'<>:;,)]+",
)


class ToolFailure(ToolError):  # noqa: N818 - the name the tool sets use
    """A tool call that did not work; the text is shown to the model as the result of the call (`is_error`)."""


@dataclass
class CallInfo:
    """What a tool handler tells about its call (the rest is derived from the arguments)."""

    draft: str | None = None
    nodes: list[str] = field(default_factory=list)
    revision: int | None = None
    focus: str | None = None
    summary: str | None = None
    result_summary: str | None = None


def scrub(message: str, *secrets_: str | None) -> str:
    """Return the message for the client without file paths and without the given secrets (a log on standard error may keep the full text)."""
    for secret in secrets_:
        if secret:
            message = message.replace(secret, "***")
    return _PATH.sub("<path>", message)


def max_chars() -> int:
    """Return the length at which answers are cut (`FACHWERK_MCP_MAX_CHARS`, between 2,000 and 200,000)."""
    try:
        return min(
            max(
                int(os.environ.get("FACHWERK_MCP_MAX_CHARS", DEFAULT_MAX_CHARS)),
                MIN_MAX_CHARS,
            ),
            MAX_MAX_CHARS,
        )
    except ValueError:
        return DEFAULT_MAX_CHARS


def text(value: object) -> Block:
    """Return a text block (a text as it is, anything else as indented JSON)."""
    return {
        "type": "text",
        "text": (
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False, indent=2)
        ),
    }


def limit_output(
    content: list[Block],
    *,
    paged: bool = False,
    offset: int = 0,
) -> list[Block]:
    """Cut a very long text answer; a paged tool continues with `offset` (characters of the joined text), other blocks stay with the first part."""
    limit = max_chars()
    offset = offset if paged else 0
    texts = [c["text"] for c in content if c.get("type") == "text"]
    if offset == 0 and sum(len(t) for t in texts) <= limit:
        return content
    joined = "\n\n".join(texts)
    if offset >= len(joined):
        return [
            text(
                f"No content from offset={offset}; the answer has {len(joined)} characters.",
            ),
        ]
    end = min(offset + limit, len(joined))
    if end < len(joined):
        cut = joined.rfind("\n", offset + limit * 4 // 5, end)
        end = cut if cut > offset else end
    if len(joined) - end:
        how = (
            f"The same call with offset={end} returns the rest."
            if paged
            else "The answer is too long for this tool; ask more narrowly (for example with fewer operations)."
        )
        note = f"[Shortened: characters {offset} to {end} of {len(joined)}. {how}]"
    else:
        note = f"[End of the answer (characters {offset} to {end}).]"
    return [
        *([c for c in content if c.get("type") != "text"] if offset == 0 else []),
        text(joined[offset:end] + "\n\n" + note),
    ]
