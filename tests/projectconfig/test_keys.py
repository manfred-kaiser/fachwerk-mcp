# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The keys a proposal may name, their values, and the keys that only the user sets."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.project_settings import USER_ONLY_GATE_KEYS
from fachwerk_mcp.projectconfig import keys

if TYPE_CHECKING:
    from pathlib import Path


def problems(root: Path, **changes: object) -> tuple[str, ...]:
    return keys.check(changes, root).problems


def test_every_documented_key_is_known() -> None:
    assert set(keys.NAMES) == {
        "python",
        "source_roots",
        "test_runner",
        "test_command",
        "ignore",
        "protected",
        "language_server",
        "gate_mode",
    }


def test_valid_values_are_accepted_and_normalised(project: Path) -> None:
    (project / "lib").mkdir()
    checked = keys.check(
        {
            "python": sys.executable,
            "source_roots": ["src", "lib/"],
            "test_runner": "unittest",
            "test_command": "  python  -m unittest ",
            "ignore": ["build/", "*.generated.py"],
            "protected": ["*.pem"],
            "language_server": False,
            "gate_mode": "strict",
        },
        project,
    )
    assert not checked.problems
    assert checked.values["source_roots"] == ["src", "lib"]
    assert checked.values["test_command"] == "python -m unittest"
    assert checked.values["language_server"] is False


def test_the_nested_form_of_the_gate_mode_is_the_same_key(project: Path) -> None:
    flat = keys.check({"gate_mode": "off"}, project)
    nested = keys.check({"code_gate": {"mode": "off"}}, project)
    dotted = keys.check({"code_gate.mode": "off"}, project)
    assert flat == nested == dotted


def test_null_clears_a_key(project: Path) -> None:
    checked = keys.check({"ignore": None}, project)
    assert checked.values == {"ignore": None}
    assert not checked.problems


@pytest.mark.parametrize("key", sorted({*USER_ONLY_GATE_KEYS, "tools", "steps"}))
def test_the_keys_that_weaken_the_checks_are_never_proposed(
    project: Path,
    key: str,
) -> None:
    found = keys.check({"code_gate": {key: "x"}}, project)
    assert not found.values
    assert "only be set by the user" in found.problems[0]
    assert problems(project, **{f"code_gate.{key}": "x"})[0] == found.problems[0]


@pytest.mark.parametrize(
    "key",
    [
        "level",
        "access_level",
        "roots",
        "allowed_roots",
        "read_only",
        "exclude_tools",
        "profile",
        "sandbox",
        "protect_git",
        "paths_ro",
        "paths_rw",
        "programs",
        "commands",
    ],
)
def test_the_keys_that_widen_what_the_model_may_do_are_never_proposed(
    project: Path,
    key: str,
) -> None:
    found = keys.check({key: "run"}, project)
    assert not found.values
    assert "never proposed" in found.problems[0]


def test_an_unknown_key_names_the_known_ones(project: Path) -> None:
    (message,) = problems(project, colour="red")
    assert "not a setting" in message
    assert "gate_mode" in message


def test_one_wrong_key_refuses_nothing_else_is_taken_quietly(project: Path) -> None:
    found = keys.check({"gate_mode": "strict", "roots": ["/"]}, project)
    assert found.values == {"gate_mode": "strict"}
    assert len(found.problems) == 1


def test_an_empty_proposal_is_a_problem(project: Path) -> None:
    assert problems(project) == ("the proposal changes nothing",)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("python", "bin/python"),
        ("python", "/no/such/python"),
        ("python", 3),
        ("source_roots", ["missing"]),
        ("source_roots", ["../outside"]),
        ("source_roots", "src"),
        ("test_runner", "nose"),
        ("test_command", "pytest; rm -rf /"),
        ("test_command", "pytest $(id)"),
        ("test_command", "-m pytest"),
        ("test_command", ""),
        ("ignore", ["/etc"]),
        ("ignore", ["~/x"]),
        ("ignore", ["a/../../b"]),
        ("ignore", [""]),
        ("ignore", "build/"),
        ("protected", ["a\nb"]),
        ("language_server", "false"),
        ("gate_mode", "lenient"),
    ],
)
def test_wrong_values_are_refused_with_the_key_named(
    project: Path,
    key: str,
    value: object,
) -> None:
    (message,) = problems(project, **{key: value})
    assert message.startswith(f"{key}:")


def test_a_source_root_cannot_leave_the_project_by_a_link(
    project: Path,
    tmp_path: Path,
) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (project / "link").symlink_to(outside)
    (message,) = problems(project, source_roots=["link"])
    assert "not a folder of the project" in message
