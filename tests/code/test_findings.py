# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The one-line text of a finding: first line of the message, cut at a word."""

from __future__ import annotations

from fachwerk_mcp.code.findings import short_message


def test_a_short_one_line_message_stays_as_it_is() -> None:
    assert short_message("Cannot resolve `x`") == "Cannot resolve `x`"


def test_only_the_first_line_of_a_message_is_kept() -> None:
    text = "Cannot resolve `x`\ninfo: Searched in the following paths\ninfo: 1. a"
    assert short_message(text) == "Cannot resolve `x`"


def test_a_long_message_is_cut_at_a_word_and_ends_with_an_ellipsis() -> None:
    cut = short_message("alpha beta gamma delta epsilon", 20)
    assert cut == "alpha beta gamma..."
    assert len(cut) <= 20
