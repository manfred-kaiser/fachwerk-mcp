# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Content-Length framing of the Language Server Protocol (pure parser and writer, no I/O)."""

from __future__ import annotations

import json
from typing import Any

MAX_MESSAGE = 8 * 1024 * 1024
MAX_HEADER = 4096
MAX_LENGTH_DIGITS = 12
ERR_HEADER_TOO_LONG = "header too long"
ERR_INVALID_JSON = "invalid JSON"
ERR_MESSAGE_IS_NOT_AN_OBJECT = "message is not an object"
ERR_BROKEN_HEADER_LINE = "broken header line"
ERR_INVALID_CONTENT_LENGTH = "invalid Content-Length"
ERR_CONTENT_LENGTH_MISSING = "Content-Length missing"
ERR_MESSAGE_TOO_LARGE = "message too large"


class FramingError(ValueError):
    """The byte stream is not valid LSP framing (broken header, too large, invalid JSON)."""


def encode(message: dict[str, Any]) -> bytes:
    """Return one JSON-RPC message with its `Content-Length` header."""
    body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8",
    )
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


class Parser:  # pylint: disable=too-few-public-methods
    """Collects bytes in any chunking and yields complete messages. Raises FramingError; after an error the parser is unusable."""

    def __init__(self, max_message: int = MAX_MESSAGE) -> None:
        """Set the size limit for one message body."""
        self.max_message = max_message
        self._buf = bytearray()
        self._need: int | None = None
        self._failed: FramingError | None = None

    def feed(self, data: bytes) -> list[dict[str, Any]]:
        """Add bytes and return all messages that are complete now.

        A framing error after good messages in the same chunk is raised by the next call, so the good messages are not lost.
        """
        if self._failed is not None:
            raise self._failed
        out: list[dict[str, Any]] = []
        try:
            self._buf += data
            self._parse(out)
        except FramingError as exc:
            if not out:
                raise
            self._failed = exc
        return out

    def _parse(self, out: list[dict[str, Any]]) -> None:
        """Move all complete messages from the buffer to `out`."""
        while True:
            if self._need is None:
                end = self._buf.find(b"\r\n\r\n")
                if end < 0:
                    if len(self._buf) > MAX_HEADER:
                        raise FramingError(ERR_HEADER_TOO_LONG)
                    return
                if end > MAX_HEADER:
                    raise FramingError(ERR_HEADER_TOO_LONG)
                self._need = self._length(bytes(self._buf[:end]))
                del self._buf[: end + 4]
            if len(self._buf) < self._need:
                return
            body = bytes(self._buf[: self._need])
            del self._buf[: self._need]
            self._need = None
            try:
                msg = json.loads(body.decode("utf-8"))
            except ValueError as exc:
                raise FramingError(ERR_INVALID_JSON) from exc
            if not isinstance(msg, dict):
                raise FramingError(ERR_MESSAGE_IS_NOT_AN_OBJECT)
            out.append(msg)

    def _length(self, header: bytes) -> int:
        """Read Content-Length from the header lines and check the limit."""
        length: int | None = None
        for line in header.split(b"\r\n"):
            name, sep, value = line.partition(b":")
            if not sep:
                raise FramingError(ERR_BROKEN_HEADER_LINE)
            if name.strip().lower() == b"content-length":
                text = value.strip()
                if not text.isdigit() or len(text) > MAX_LENGTH_DIGITS:
                    raise FramingError(ERR_INVALID_CONTENT_LENGTH)
                length = int(text)
        if length is None:
            raise FramingError(ERR_CONTENT_LENGTH_MISSING)
        if length > self.max_message:
            raise FramingError(ERR_MESSAGE_TOO_LARGE)
        return length
