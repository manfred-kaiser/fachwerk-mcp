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

    #: what the first request read from the cache and wrote to it: a cold cache there makes a run dearer, whatever the tools do
    first_cache_read_tokens: int = 0
    first_cache_write_tokens: int = 0

    turns: int = 0
    seconds: float = 0.0
    output_tokens: int = 0
    #: the tokens of all requests of the run that were not cached, read from the cache and written to the cache
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    #: the cost of the run in US dollars, as Claude Code reports it
    cost_usd: float = 0.0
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


def _count_calls(message: dict[str, object], counts: dict[str, int]) -> None:
    """Count the calls of the server and the edits of Python files in the content of one request."""
    content = message.get("content")
    for part in content if isinstance(content, list) else []:
        if part.get("type") == "tool_use":
            counts["server"] += str(part.get("name", "")).startswith(SERVER_TOOL_PREFIX)
            counts["edits"] += _is_python_edit(part)


def _count_errors(message: dict[str, object], counts: dict[str, int]) -> None:
    """Count the results of tools that the client marks as errors."""
    content = message.get("content")
    for part in content if isinstance(content, list) else []:
        counts["errors"] += (
            part.get("type") == "tool_result" and part.get("is_error") is True
        )


def parse(text: str) -> Metrics:
    """Return the metrics of a stream; a stream without the final `result` event is marked as not finished."""
    counts = {"server": 0, "edits": 0, "errors": 0}
    contexts: list[int] = []
    first_usage: object = None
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
            if not contexts:
                first_usage = message.get("usage")
            contexts.append(_context(message.get("usage")))
            _count_calls(message, counts)
        elif kind == "user" and isinstance(message, dict):
            _count_errors(message, counts)
        elif kind == "result":
            result = event
    usage = result.get("usage")
    totals = usage if isinstance(usage, dict) else {}
    first = first_usage if isinstance(first_usage, dict) else {}
    return Metrics(
        first_cache_read_tokens=int(_number(first.get("cache_read_input_tokens"))),
        first_cache_write_tokens=int(_number(first.get("cache_creation_input_tokens"))),
        turns=int(_number(result.get("num_turns"))),
        seconds=round(_number(result.get("duration_ms")) / 1000, 1),
        output_tokens=int(_number(totals.get("output_tokens"))),
        input_tokens=int(_number(totals.get("input_tokens"))),
        cache_read_tokens=int(_number(totals.get("cache_read_input_tokens"))),
        cache_write_tokens=int(_number(totals.get("cache_creation_input_tokens"))),
        cost_usd=round(_number(result.get("total_cost_usd")), 4),
        first_context=contexts[0] if contexts else 0,
        last_context=contexts[-1] if contexts else 0,
        server_calls=counts["server"],
        native_python_edits=counts["edits"],
        tool_errors=counts["errors"],
        answer=str(result.get("result") or ""),
        finished=bool(result) and result.get("is_error") is not True,
    )
