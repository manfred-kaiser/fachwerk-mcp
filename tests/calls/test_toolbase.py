# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Text blocks, scrubbing and the length limit of tool answers."""

from __future__ import annotations

import json
import re

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fachwerk_mcp.calls import toolbase


@pytest.fixture(autouse=True)
def _default_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FACHWERK_MCP_MAX_CHARS", raising=False)


def test_text_keeps_a_string_and_writes_anything_else_as_json() -> None:
    assert toolbase.text("hello") == {"type": "text", "text": "hello"}
    block = toolbase.text({"a": "ü"})
    assert json.loads(block["text"]) == {"a": "ü"}
    assert "ü" in block["text"]


def test_scrub_hides_paths_and_secrets() -> None:
    message = (
        "failed at /home/me/project/a.py and C:\\Users\\me\\x.py with token abc123"
    )
    cleaned = toolbase.scrub(message, "abc123", None, "")
    assert "/home/me" not in cleaned
    assert "C:\\Users" not in cleaned
    assert "abc123" not in cleaned
    assert cleaned.count("<path>") == 2
    assert "***" in cleaned


def test_a_tool_failure_is_a_tool_error_of_the_sdk() -> None:
    assert issubclass(toolbase.ToolFailure, ToolError)


def test_call_info_has_empty_defaults() -> None:
    info = toolbase.CallInfo()
    assert not info.nodes
    assert info.draft is None
    assert toolbase.CallInfo().nodes is not info.nodes


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, toolbase.DEFAULT_MAX_CHARS),
        ("10", toolbase.MIN_MAX_CHARS),
        ("9999999", toolbase.MAX_MAX_CHARS),
        ("5000", 5000),
        ("nonsense", toolbase.DEFAULT_MAX_CHARS),
    ],
)
def test_max_chars(
    value: str | None, expected: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    if value is not None:
        monkeypatch.setenv("FACHWERK_MCP_MAX_CHARS", value)
    assert toolbase.max_chars() == expected


def test_a_short_answer_is_returned_unchanged() -> None:
    content = [toolbase.text("short")]
    assert toolbase.limit_output(content) is content


def test_a_long_answer_is_cut_with_a_note(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACHWERK_MCP_MAX_CHARS", "2000")
    body = "\n".join(f"line {n:04d}" for n in range(1000))
    (block,) = toolbase.limit_output([toolbase.text(body)])
    assert len(block["text"]) < 2300
    assert "[Shortened: characters 0 to" in block["text"]
    assert "too long for this tool" in block["text"]


def test_a_paged_answer_continues_with_the_offset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FACHWERK_MCP_MAX_CHARS", "2000")
    body = "\n".join(f"line {n:04d}" for n in range(1000))
    collected = ""
    offset = 0
    for _ in range(100):
        (block,) = toolbase.limit_output(
            [toolbase.text(body)], paged=True, offset=offset
        )
        part, _, note = block["text"].rpartition("\n\n[")
        collected += part
        if note.startswith("End of the answer"):
            break
        assert "offset=" in note
        found = re.search(r"offset=(\d+)", note)
        assert found is not None
        offset = int(found.group(1))
    # The cuts fall on line ends, so what was collected is the body without the newlines at the cuts.
    assert collected.replace("\n", "") == body.replace("\n", "")


def test_an_offset_behind_the_end_says_so() -> None:
    (block,) = toolbase.limit_output([toolbase.text("abc")], paged=True, offset=50)
    assert "No content from offset=50" in block["text"]


def test_an_offset_is_ignored_for_a_tool_that_is_not_paged() -> None:
    content = [toolbase.text("abc")]
    assert toolbase.limit_output(content, offset=50) is content


def test_other_blocks_stay_with_the_first_part(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACHWERK_MCP_MAX_CHARS", "2000")
    image = {"type": "image", "data": "x", "mimeType": "image/png"}
    out = toolbase.limit_output([image, toolbase.text("x" * 5000)])
    assert out[0] == image
    assert len(out) == 2
