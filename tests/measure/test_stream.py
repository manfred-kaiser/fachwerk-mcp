# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Reading the stream of Claude Code."""

from __future__ import annotations

import json

from fachwerk_mcp.measure import stream


def lines(*events: object) -> str:
    return "\n".join(json.dumps(event) for event in events)


def assistant(context: int, *calls: tuple[str, dict[str, object]]) -> dict[str, object]:
    return {
        "type": "assistant",
        "message": {
            "usage": {"input_tokens": 1, "cache_read_input_tokens": context - 1},
            "content": [
                {"type": "tool_use", "name": name, "input": arguments}
                for name, arguments in calls
            ],
        },
    }


def test_turns_time_tokens_and_the_growth_of_the_context() -> None:
    metrics = stream.parse(
        lines(
            assistant(1000, ("mcp__fachwerk__code_find_references", {})),
            {
                "type": "user",
                "message": {
                    "content": [{"type": "tool_result", "is_error": True}],
                },
            },
            assistant(1800, ("Edit", {"file_path": "a.py"})),
            assistant(2000, ("Edit", {"file_path": "notes.md"})),
            {
                "type": "result",
                "num_turns": 4,
                "duration_ms": 12345,
                "usage": {"output_tokens": 77},
                "result": "done",
            },
        )
    )
    assert metrics.turns == 4
    assert metrics.seconds == 12.3
    assert metrics.output_tokens == 77
    assert metrics.first_context == 1000
    assert metrics.context_growth == 1000
    assert metrics.server_calls == 1
    assert metrics.native_python_edits == 1
    assert metrics.tool_errors == 1
    assert metrics.answer == "done"
    assert metrics.finished


def test_a_stream_without_the_result_is_not_finished() -> None:
    metrics = stream.parse(lines(assistant(500)) + "\nnot json\n[1]")
    assert not metrics.finished
    assert metrics.turns == 0
    assert metrics.first_context == 500


def test_an_error_result_is_not_finished() -> None:
    assert not stream.parse(lines({"type": "result", "is_error": True})).finished


def test_an_empty_stream_gives_zeros() -> None:
    assert stream.parse("") == stream.Metrics()
