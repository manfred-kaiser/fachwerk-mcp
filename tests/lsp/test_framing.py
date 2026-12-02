# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Content-Length framing: pure parser and writer."""

from __future__ import annotations

import json

import pytest

from fachwerk_mcp.lsp import framing


def test_roundtrip_in_one_byte_pieces() -> None:
    data = framing.encode({"id": 1, "x": "\u00e4\u00f6\u00fc\u20ac"}) + framing.encode(
        {"id": 2}
    )
    parser = framing.Parser()
    out: list[dict[str, object]] = []
    for i in range(len(data)):
        out += parser.feed(data[i : i + 1])
    assert [m["id"] for m in out] == [1, 2]
    assert out[0]["x"] == "\u00e4\u00f6\u00fc\u20ac"


def test_two_messages_in_one_chunk() -> None:
    data = framing.encode({"id": 1}) + framing.encode({"id": 2})
    assert len(framing.Parser().feed(data)) == 2


def test_encode_announces_the_length_in_bytes() -> None:
    data = framing.encode({"x": "\u20ac"})
    header, _, body = data.partition(b"\r\n\r\n")
    assert header == b"Content-Length: %d" % len(body)
    assert json.loads(body) == {"x": "\u20ac"}


def test_too_large_message() -> None:
    with pytest.raises(framing.FramingError, match="too large"):
        framing.Parser(100).feed(b"Content-Length: 101\r\n\r\n")


@pytest.mark.parametrize(
    "bad",
    [
        b"Foo\r\n\r\n",
        b"Content-Length: abc\r\n\r\n",
        b"X: 1\r\n\r\n",
        b"Content-Length: -5\r\n\r\n",
    ],
)
def test_broken_headers(bad: bytes) -> None:
    with pytest.raises(framing.FramingError):
        framing.Parser().feed(bad)


def test_header_without_end_is_limited() -> None:
    with pytest.raises(framing.FramingError, match="header too long"):
        framing.Parser().feed(b"A" * 10000)


@pytest.mark.parametrize("body", [b"{nope", b"[1]"])
def test_invalid_json_and_non_object(body: bytes) -> None:
    with pytest.raises(framing.FramingError):
        framing.Parser().feed(b"Content-Length: %d\r\n\r\n" % len(body) + body)


def test_good_messages_before_an_error_are_not_lost() -> None:
    parser = framing.Parser()
    out = parser.feed(framing.encode({"id": 1}) + b"Bogus\r\n\r\n")
    assert out == [{"id": 1}]
    with pytest.raises(framing.FramingError):
        parser.feed(b"")
