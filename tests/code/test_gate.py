# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The write gate: syntax, structure, what blocks (only what is new), all or nothing over several files, the report and the settings of the gate."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.findings import Finding, new_findings
from fachwerk_mcp.code.gate import (
    BatchVerdict,
    CodeGate,
    Verdict,
    describe_deleted_file,
)
from fachwerk_mcp.code.project_settings import GateSettings, read_gate_config
from fachwerk_mcp.code.pyast import find_definition, head_dump

if TYPE_CHECKING:
    from pathlib import Path

BAD = "def bad(value: int) -> bool:\n    return value is 1\n"
BIG = (
    "LIMIT = 3\n\n\ndef used() -> int:\n    return LIMIT\n\n\n"
    "def helper() -> int:\n    return 1\n\n\n"
    "class Box:\n    def a(self) -> int:\n        return 1\n\n    def b(self) -> int:\n        return 2\n"
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    return folder


@pytest.fixture
def gate(root: Path) -> CodeGate:
    return CodeGate(root)


# -- syntax and structure ---------------------------------------------------------------------------------


def test_code_that_does_not_parse_is_never_written(gate: CodeGate) -> None:
    verdict = gate.check("a.py", "x = 1\n", "def broken(:\n")
    assert "not be valid Python" in verdict.blocked
    assert "Nothing was written" in verdict.blocked


def test_a_file_that_is_not_python_skips_the_python_checks(gate: CodeGate) -> None:
    verdict = gate.check("notes.md", "# a\n", "# b\n")
    assert verdict.blocked == ""
    assert verdict.report().startswith("Checks: none (not a Python file)")


def test_a_change_outside_of_the_intended_definition_is_refused(
    gate: CodeGate,
) -> None:
    before = "def a() -> int:\n    return 1\n\n\ndef b() -> int:\n    return 2\n"
    after = "def a() -> int:\n    return 10\n\n\ndef b() -> int:\n    return 20\n"
    verdict = gate.check("m.py", before, after, ("subtree", "a"))
    assert "outside of what was meant" in verdict.blocked
    assert "changed b" in verdict.blocked


def test_the_definitions_a_tool_put_in_must_keep_their_signature(
    gate: CodeGate,
) -> None:
    before = "def a(n):\n    return n\n"
    after = "def a(n):\n    return n + 1\n"
    node = find_definition(ast.parse(after), ["a"])
    assert node is not None
    assert gate.check("m.py", before, after, None, {"a": head_dump(node)}).blocked == ""
    other = find_definition(ast.parse("def a(n, m):\n    pass\n"), ["a"])
    assert other is not None
    changed = gate.check("m.py", before, after, None, {"a": head_dump(other)})
    assert "does not have the intended signature" in changed.blocked
    missing = gate.check("m.py", before, after, None, {"gone": "x"})
    assert "does not stand in the expected place" in missing.blocked


def test_a_new_serious_finding_blocks_and_an_old_one_does_not(gate: CodeGate) -> None:
    assert "value is 1" in gate.check("m.py", "", BAD).blocked
    old = gate.check("m.py", BAD, BAD + "\n\nVALUE = 1\n")
    assert old.blocked == ""
    assert old.legacy == 1


def test_the_text_is_written_as_submitted(gate: CodeGate) -> None:
    ugly = "import os\nx=1;y  =2\n"
    assert gate.check("m.py", "", ugly).text == ugly


# -- all or nothing over several files ---------------------------------------------------------------------


def test_a_batch_with_one_blocked_file_writes_nothing_to_any_file(
    gate: CodeGate,
) -> None:
    batch = gate.check_batch(
        {"good.py": ("x = 1\n", "x = 2\n"), "bad.py": ("y = 1\n", BAD)}
    )
    assert isinstance(batch, BatchVerdict)
    assert not batch.writable
    assert "all or nothing" in batch.blocked
    assert "bad.py:" in batch.blocked
    assert "good.py:" not in batch.blocked
    assert (
        batch.verdicts["good.py"].blocked == ""
    ), "its own verdict is fine, the batch is not"


def test_a_batch_without_a_problem_is_writable(gate: CodeGate) -> None:
    batch = gate.check_batch({"a.py": ("x = 1\n", "x = 2\n"), "b.py": ("", "y = 1\n")})
    assert batch.writable
    assert batch.blocked == ""
    assert set(batch.verdicts) == {"a.py", "b.py"}


def test_a_batch_names_every_blocked_file(gate: CodeGate) -> None:
    batch = gate.check_batch({"p.py": ("", "def (:\n"), "q.py": ("", BAD)})
    assert "p.py:" in batch.blocked
    assert "q.py:" in batch.blocked


def test_a_refused_batch_leaves_no_new_file_behind(gate: CodeGate, root: Path) -> None:
    gate.check_batch({"new/mod.py": ("", BAD)})
    assert not (root / "new").exists()


# -- read only ---------------------------------------------------------------------------------------------


def test_a_read_only_check_lists_what_would_block(gate: CodeGate) -> None:
    verdict = gate.check_read_only("m.py", BAD)
    assert verdict.blocked == ""
    assert verdict.errors == 1
    assert "would block a write" in verdict.report()


# -- what a deleted file defined ---------------------------------------------------------------------------


def test_a_deleted_file_is_described_by_what_it_defined() -> None:
    text = describe_deleted_file("pkg/mod.py", BIG)
    assert text.startswith("Deleted file pkg/mod.py (")
    assert "it defined: used, helper, Box, variable LIMIT." in text
    assert describe_deleted_file("pkg/empty.py", "# nothing\n").endswith(
        "it defined nothing at module level."
    )
    assert (
        describe_deleted_file("notes.md", "a\nb\n")
        == "Deleted file notes.md (2 lines)."
    )
    assert (
        describe_deleted_file("bad.py", "def (:\n") == "Deleted file bad.py (1 lines)."
    )


def test_a_long_list_of_removed_names_is_capped() -> None:
    many = "".join(f"def f{n}() -> int:\n    return {n}\n\n\n" for n in range(12))
    text = describe_deleted_file("m.py", many)
    assert "f0, f1" in text
    assert "+4 more" in text


# -- the report --------------------------------------------------------------------------------------------


def test_findings_are_sorted_errors_first_and_doubles_are_removed() -> None:
    warning = Finding(1, "W1", "warn", "lint", 0, "ruff", "warning")
    first = Finding(5, "X1", "same problem", "lint", 0, "ruff")
    second = Finding(5, "X1", "same problem", "lint", 0, "ty")
    error = Finding(9, "E1", "boom", "lint", 0, "ruff")
    merged = CodeGate.merge_findings([warning, first, second, error])
    assert merged == [first, error, warning]


def test_the_report_caps_findings_and_counts_the_rest_by_rule() -> None:
    found = [
        Finding(n, "E501" if n % 2 else "W291", "x", "lint", 0, "ruff", "warning")
        for n in range(1, 21)
    ]
    verdict = Verdict("x = 1\n" * 25, "m.py", findings=found)
    lines = verdict.finding_lines()
    assert len([line for line in lines if line.startswith("- ")]) == 10
    assert lines[-1].startswith("(+10 more findings, by rule:")
    assert "`check` with all_findings=true shows all" in lines[-1]
    assert len(verdict.finding_lines(limit=20)) > len(lines)


def test_a_rule_that_is_only_the_name_of_the_source_is_not_repeated() -> None:
    verdict = Verdict(
        "x\n", "m.py", findings=[Finding(1, "ty", "text", "lint", 3, "ty")]
    )
    assert verdict.finding_lines()[0] == "- m.py:1:3 ty [error] text"


def test_the_card_line_is_short() -> None:
    assert Verdict("", "m.py", light_line="Checks: syntax ok").card_line() == (
        "Checks: syntax ok"
    )
    assert Verdict("", "notes.md").card_line() == "Checks: none (not a Python file)"


def test_new_findings_ignore_the_position() -> None:
    old = [Finding(1, "A", "t"), Finding(2, "A", "t")]
    found = [Finding(7, "A", "t"), Finding(8, "A", "t"), Finding(9, "A", "t")]
    assert [f.line for f in new_findings(found, old)] == [9]


def test_the_report_puts_the_time_line_right_after_the_checks() -> None:
    verdict = Verdict(
        "x = 1\n",
        "m.py",
        light_line="Checks: ok",
        timing="Time: 9.4 s (ruff 6.8, rest 2.6)",
    )
    lines = verdict.report().splitlines()
    assert lines[0].startswith("Checks:")
    assert lines[1] == "Time: 9.4 s (ruff 6.8, rest 2.6)"
    assert "Time:" not in Verdict("x = 1\n", "m.py").report()


# -- code the agent submits --------------------------------------------------------------------------------


def test_prepare_code_refuses_what_is_not_python(gate: CodeGate) -> None:
    with pytest.raises(ValueError, match="not valid Python"):
        gate.prepare_code("def broken(:\n", 0)
    with pytest.raises(ValueError, match="Nothing was written"):
        gate.prepare_code("    def broken(:\n        pass\n", 4)


def test_prepare_code_indents_to_the_target_column(gate: CodeGate) -> None:
    text, formatted, note = gate.prepare_code("def f(self):\n    return 1\n", 4)
    assert text == "    def f(self):\n        return 1"
    assert (formatted, note) == (False, "")


def test_prepare_code_keeps_code_that_has_the_indentation_of_the_file(
    gate: CodeGate,
) -> None:
    code = '    def f(self):\n        return """a\nb"""\n'
    text, _formatted, note = gate.prepare_code(code, 4)
    assert text == code.strip("\n")
    assert note == ""


def test_prepare_code_warns_about_multiline_strings_it_had_to_indent(
    gate: CodeGate,
) -> None:
    code = 'def f():\n    return """a\nb"""\n'
    _text, _formatted, note = gate.prepare_code(code, 4)
    assert "multi-line strings were indented" in note


# -- configuration -----------------------------------------------------------------------------------------


def test_the_gate_reads_its_table_from_the_user_configuration(
    root: Path, tmp_path: Path
) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[code_gate]\nmissing_tool = "warn"\n', encoding="utf-8")
    assert CodeGate.from_config(root, config).settings.missing_tool == "warn"


def test_the_table_of_the_project_replaces_the_keys_of_the_global_one(
    root: Path, tmp_path: Path
) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[code_gate]\nmissing_tool = "warn"\n', encoding="utf-8")
    gate = CodeGate.from_config(root, config, overrides={"missing_tool": "block"})
    assert gate.settings.missing_tool == "block"


def test_a_missing_or_broken_configuration_gives_the_defaults(
    root: Path, tmp_path: Path
) -> None:
    broken = tmp_path / "broken.toml"
    broken.write_text("[code_gate\n", encoding="utf-8")
    assert read_gate_config(broken) == {}
    assert read_gate_config(tmp_path / "missing.toml") == {}
    assert read_gate_config(None) == {}
    assert CodeGate.from_config(root, broken).settings.missing_tool == "block"


@pytest.mark.parametrize("profile", ["recommended", "project", "custom"])
def test_a_former_profile_is_refused_with_a_message(profile: str) -> None:
    settings = GateSettings.from_table({"profile": profile})
    assert any(
        profile in problem and "light" in problem for problem in settings.problems
    )
    assert settings.missing_tool == "block"


@pytest.mark.parametrize("key", ["mode", "steps", "tools", "chosen", "chain", "pylint"])
def test_a_removed_setting_is_named_not_silently_ignored(key: str) -> None:
    problems = GateSettings.from_table({key: "x"}).problems
    assert any(
        f"code_gate.{key}" in p and "does not exist any more" in p for p in problems
    )


def test_the_profile_light_and_a_known_key_have_no_problem() -> None:
    assert not GateSettings.from_table(
        {"profile": "light", "missing_tool": "warn"}
    ).problems
    assert GateSettings.from_table({"missing_tool": "nonsense"}).problems
    assert GateSettings.from_table({"other": 1}).problems


def test_advice_is_labelled_as_a_hint_and_a_blocking_finding_keeps_its_severity() -> (
    None
):
    verdict = Verdict(
        "x\n",
        "m.py",
        findings=[
            Finding(1, "F821", "undefined name", "name", 1, "ruff", "error"),
            Finding(2, "F401", "unused", "advice", 1, "ruff", "error"),
            Finding(3, "missing-argument", "text", "type", 1, "ty", "warning"),
        ],
    )
    lines = [row for row in verdict.finding_lines() if row.startswith("- ")]
    assert "[error]" in lines[0]
    assert "[hint]" in lines[1]
    assert "[hint]" in lines[2]
