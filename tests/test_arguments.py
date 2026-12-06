# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The check of the argument names of a tool call: what it says about unknown and missing names."""

from __future__ import annotations

from fachwerk_mcp.arguments import Arguments

#: the input schema of a tool with two required text arguments and one with a default, as the SDK makes it
SCHEMA = {
    "properties": {
        "path": {"type": "string"},
        "old_string": {"type": "string"},
        "new_string": {"type": "string"},
        "mode": {"type": "string", "default": "literal"},
    },
    "required": ["path", "old_string", "new_string"],
}
KNOWN = Arguments.from_schema(SCHEMA)


def test_the_arguments_come_from_the_schema() -> None:
    assert KNOWN.names == ("path", "old_string", "new_string", "mode")
    assert KNOWN.required == {"path", "old_string", "new_string"}
    assert KNOWN.listing() == "path*, old_string*, new_string*, mode"
    nothing = Arguments.from_schema({})
    assert (nothing.names, nothing.required) == ((), frozenset())


def test_right_names_are_no_problem() -> None:
    given = {"path": "a", "old_string": "b", "new_string": "c"}
    assert not KNOWN.problem("edit", given)
    assert not KNOWN.problem("edit", {**given, "mode": "regex"})


def test_an_unknown_name_gets_the_closest_real_one() -> None:
    text = KNOWN.problem("edit", {"path": "a", "old_text": "b", "new_text": "c"})
    assert "unknown argument old_text (did you mean old_string?)" in text
    assert "unknown argument new_text (did you mean new_string?)" in text
    assert "missing old_string, new_string" in text
    assert "Arguments: path*, old_string*, new_string*, mode (* required)." in text
    assert text.endswith("Nothing was done.")


def test_a_misspelt_optional_name_is_not_ignored() -> None:
    given = {"path": "a", "old_string": "b", "new_string": "c", "mod": "regex"}
    text = KNOWN.problem("edit", given)
    assert "unknown argument mod (did you mean mode?)" in text
    assert "missing" not in text


def test_a_name_that_resembles_nothing_gets_no_guess() -> None:
    given = {"path": "a", "old_string": "b", "new_string": "c", "zzz": 1}
    text = KNOWN.problem("edit", given)
    assert "unknown argument zzz." in text
    assert "did you mean" not in text


def test_a_missing_name_alone_is_named() -> None:
    text = KNOWN.problem("edit", {"path": "a", "old_string": "b"})
    assert text.startswith("edit: missing new_string. Arguments:")
