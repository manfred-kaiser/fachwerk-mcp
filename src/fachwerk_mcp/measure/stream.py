# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Read what Claude Code wrote in `--output-format stream-json`: turns, time, tokens, the tools it called."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final

SERVER_TOOL_PREFIX: Final = "mcp__fachwerk"
FILE_TOOLS: Final = frozenset({"Edit", "Write", "MultiEdit"})
PYTHON_SUFFIXES: Final = (".py", ".pyi")


@dataclass(frozen=True)
class Metrics:
    """What one run of the agent shows."""

    turns: int = 0
    seconds: float = 0.0
    output_tokens: int = 0
    #: the tokens of the context in the first and in the last request; the difference is what the work itself added
    first_context: int = 0
    last_context: int = 0
    server_calls: int = 0
    native_python_edits: int = 0
    tool_errors: int = 0
    answer: str = ""
    finished: bool = False

    @property
    def context_growth(self) -> int:
        """Return the tokens the work added to the context."""
        return self.last_context - self.first_context


def _number(value: object) -> float:
    """Return a number of the stream; 0 for anything else."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    return float(value)


def _context(usage: object) -> int:
    """Return the tokens of the context a request had (uncached, read from the cache, written to the cache)."""
    if not isinstance(usage, dict):
        return 0
    return sum(
        int(_number(usage.get(key)))
        for key in (
            "input_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        )
    )


def _is_python_edit(part: dict[str, object]) -> bool:
    """Tell whether a tool call changes a Python file with a tool of the client."""
    if part.get("name") not in FILE_TOOLS:
        return False
    arguments = part.get("input")
    path = arguments.get("file_path", "") if isinstance(arguments, dict) else ""
    return str(path).endswith(PYTHON_SUFFIXES)


def parse(text: str) -> Metrics:
    """Return the metrics of a stream; a stream without the final `result` event is marked as not finished."""
    counts = {"server": 0, "edits": 0, "errors": 0}
    contexts: list[int] = []
    result: dict[str, object] = {}
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        message = event.get("message")
        if kind == "assistant" and isinstance(message, dict):
            contexts.append(_context(message.get("usage")))
            for part in message.get("content") or []:
                if part.get("type") == "tool_use":
                    counts["server"] += str(part.get("name", "")).startswith(
                        SERVER_TOOL_PREFIX
                    )
                    counts["edits"] += _is_python_edit(part)
        elif kind == "user" and isinstance(message, dict):
            content = message.get("content")
            for part in content if isinstance(content, list) else []:
                counts["errors"] += (
                    part.get("type") == "tool_result" and part.get("is_error") is True
                )
        elif kind == "result":
            result = event
    usage = result.get("usage")
    return Metrics(
        turns=int(_number(result.get("num_turns"))),
        seconds=round(_number(result.get("duration_ms")) / 1000, 1),
        output_tokens=int(
            _number(usage.get("output_tokens")) if isinstance(usage, dict) else 0
        ),
        first_context=contexts[0] if contexts else 0,
        last_context=contexts[-1] if contexts else 0,
        server_calls=counts["server"],
        native_python_edits=counts["edits"],
        tool_errors=counts["errors"],
        answer=str(result.get("result") or ""),
        finished=bool(result) and result.get("is_error") is not True,
    )
