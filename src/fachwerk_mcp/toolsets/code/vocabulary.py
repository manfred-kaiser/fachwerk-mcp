# Copyright 2026 Manfred Kaiser. Released under the MIT license.
# ruff: noqa: FBT003
"""The vocabulary of the tools: every name of a parameter, with the one type and the one default it has in every tool that takes it.

A contract test (`tests/toolsets/test_interface_contract.py`) compares the schema of every tool with this table, so a tool cannot bring a second name for a thing the table already names, or the same name with another type or default. A name without a default (`REQUIRED`) is required in the tools that take it, or has a default in others (for example `target`, required for a write and empty for `code_read`, which then reads the project overview).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

#: marks a name that has no single default: required in some tools
REQUIRED: Final = "<required>"


@dataclass(frozen=True)
class Name:
    """One name of the vocabulary: its type (`str`, `int`, `bool`, `Any`) and its default."""

    type: str
    default: object = REQUIRED
    #: what the name means in every tool
    meaning: str = ""


VOCABULARY: Final[dict[str, Name]] = {
    "target": Name(
        "str",
        REQUIRED,
        "what the call is about: a path, a definition, lines, a library",
    ),
    "query": Name("str", REQUIRED, "the text or the name that is searched"),
    "scope": Name(
        "str", REQUIRED, "where to search or change: a folder, a file or a glob"
    ),
    "view": Name("str", "auto", "the way `code_read` looks at its target"),
    "kind": Name("str", "", "the kind of definition"),
    "region": Name("str", "all", "the part of the text `code_grep` searches"),
    "glob": Name("str", "*.py", "a file name pattern"),
    "exclude": Name("str", "", "a file pattern to leave out"),
    "depth": Name(
        "int", -1, "levels below a definition or a file (-1: the default of the tool)"
    ),
    "precise": Name("bool", False, "ask the language server"),
    "exact": Name("bool", False, "match a name whole"),
    "ignore_case": Name("bool", False, "ignore case"),
    "multiline": Name("bool", False, "a pattern may span lines"),
    "changed": Name("bool", False, "the files that changed since the last commit"),
    "severity": Name("str", "", "the lowest severity to show"),
    "references": Name("bool", False, "also show the places that use a name"),
    "all_findings": Name("bool", False, "show every finding"),
    "limit": Name("int", 0, "how many to show (0: the default of the tool)"),
    "offset": Name("int", 0, "where to start"),
    "max_chars": Name("int", 0, "cut the answer after this many characters"),
    "context": Name("int", 0, "lines around a place"),
    "old": Name("str", REQUIRED, "the text or pattern to replace"),
    "new": Name("str", REQUIRED, "the new text, code, name or path"),
    "regex": Name("bool", False, "`old` is a regular expression"),
    "all_matches": Name("bool", False, "replace every place"),
    "where": Name("str", "after", "where new code goes"),
    "by_name": Name("bool", False, "rename by name, not by the scopes of the syntax"),
    "force": Name("bool", False, "delete although the name is still used"),
    "expected": Name("int", 0, "the number of hits the call expects"),
    "hits": Name("str", "", "the numbers of the hits to replace"),
    "dry_run": Name("bool", False, "only check and show what the call would change"),
    "start_line": Name("int", REQUIRED, "the first line of a range"),
    "end_line": Name("int", REQUIRED, "the last line of a range"),
    "line": Name("int", REQUIRED, "one line number"),
    "count": Name("int", 1, "how many changes to take back"),
    "ops": Name("Any", REQUIRED, "the changes of `code_apply_changes`"),
    "patch": Name("str", REQUIRED, "the diff of `code_apply_patch`"),
    "topic": Name("str", "", "the topic of `fachwerk`"),
    "restart": Name("str", "", "the language servers `fachwerk` starts again"),
    "self_test": Name("bool", False, "also run a self test"),
    "settings": Name("Any", REQUIRED, "the settings `config` proposes"),
    "reason": Name("str", REQUIRED, "why a change of the settings is proposed"),
}
#: the parameter every tool takes in addition (it has no entry above)
EVERYWHERE: Final = frozenset({"project"})
