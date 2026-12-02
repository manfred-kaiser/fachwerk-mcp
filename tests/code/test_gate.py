# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The write gate with scripted adapters.

The order of the steps, what blocks (only what is new), the modes, all or nothing over several files, the notices, and what a change removes. Real tools are in `test_gate_tools.py`, the language server in `test_gate_lsp.py`.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import abort
from fachwerk_mcp.code.adapter_base import Finding, StepResult
from fachwerk_mcp.code.gate import (
    BatchVerdict,
    CodeGate,
    Verdict,
    command_tools,
    describe_deleted_file,
    new_findings,
    read_gate_config,
)
from fachwerk_mcp.code.pyast import find_definition, head_dump
from tests.code.gate_support import by_text, contains, make_gate, scripted, seed

if TYPE_CHECKING:
    from pathlib import Path

OLD = "class A:\n    def f(self, n: int) -> str:\n        return self.title[:n]\n"
NEW = "class A:\n    def f(self, n: int = 3) -> str:\n        return self.title[:n]  # cut\n"
BAD_RETURN = 'def bad() -> int:\n    return "no"\n'
UNDEFINED = "def quiet() -> int:\n    return undefined_name_here\n"


def type_error(
    line: int = 3, text: str = "no __getitem__", code: str = "index"
) -> Finding:
    return Finding(line, code, text, "type", 0, "ty")


def name_error(line: int = 2) -> Finding:
    return Finding(
        line, "F821", "Undefined name `undefined_name_here`", "name", 0, "ast"
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    return folder


# -- syntax and structure ---------------------------------------------------------------------------------


def test_code_that_does_not_parse_is_never_written(root: Path) -> None:
    verdict = make_gate(root).check("a.py", "x = 1\n", "def broken(:\n")
    assert "not be valid Python" in verdict.blocked
    assert "Nothing was written" in verdict.blocked


def test_syntax_is_checked_in_mode_off_too(root: Path) -> None:
    gate = make_gate(root, mode="off")
    assert gate.check("a.py", "", "def broken(:\n").blocked
    assert gate.check("a.py", "", "x = 1\n").blocked == ""


def test_a_file_that_is_not_python_skips_the_python_checks(root: Path) -> None:
    lint = scripted(root, ("lint",), {"lint": contains("", name_error())})
    verdict = make_gate(root, lint).check("notes.md", "# a\n", "# b\n")
    assert verdict.blocked == ""
    assert not lint.calls, "a linter of Python never sees a text file"
    assert verdict.report().startswith("Checks: none (not a Python file)")


def test_a_change_outside_of_the_intended_definition_is_refused(root: Path) -> None:
    before = "def a() -> int:\n    return 1\n\n\ndef b() -> int:\n    return 2\n"
    after = "def a() -> int:\n    return 10\n\n\ndef b() -> int:\n    return 20\n"
    verdict = make_gate(root).check("m.py", before, after, ("subtree", "a"))
    assert "outside of what was meant" in verdict.blocked
    assert "changed b" in verdict.blocked


def test_the_definitions_a_tool_put_in_must_keep_their_signature(root: Path) -> None:
    before = "def a(n):\n    return n\n"
    after = "def a(n):\n    return n + 1\n"
    node = find_definition(ast.parse(after), ["a"])
    assert node is not None
    gate = make_gate(root)
    assert gate.check("m.py", before, after, None, {"a": head_dump(node)}).blocked == ""
    other = find_definition(ast.parse("def a(n, m):\n    pass\n"), ["a"])
    assert other is not None
    changed = gate.check("m.py", before, after, None, {"a": head_dump(other)})
    assert "does not have the intended signature" in changed.blocked
    missing = gate.check("m.py", before, after, None, {"gone": "x"})
    assert "does not stand in the expected place" in missing.blocked


# -- lint: only new findings block ------------------------------------------------------------------------


def test_a_new_undefined_name_blocks_the_write(root: Path) -> None:
    lint = scripted(
        root, ("lint",), {"lint": contains("undefined_name_here", name_error())}
    )
    verdict = make_gate(root, lint).check("m.py", "", UNDEFINED)
    assert "would make the run fail" in verdict.blocked
    assert "m.py:2" in verdict.blocked
    assert "undefined_name_here" in verdict.blocked


def test_an_undefined_name_the_file_had_before_does_not_block(root: Path) -> None:
    lint = scripted(
        root, ("lint",), {"lint": contains("undefined_name_here", name_error())}
    )
    after = UNDEFINED.replace("here", "here + 0")
    verdict = make_gate(root, lint).check("m.py", UNDEFINED, after)
    assert verdict.blocked == ""
    assert verdict.known == 1, "counted, not listed"
    assert not verdict.findings
    assert "1 lint findings on the changed lines existed before" in verdict.report()


def test_a_second_finding_of_the_same_kind_is_new(root: Path) -> None:
    def one_per_use(text: str) -> StepResult:
        return StepResult(findings=[name_error(2)] * text.count("undefined_name_here"))

    lint = scripted(root, ("lint",), {"lint": one_per_use})
    after = UNDEFINED + "\n\ndef again() -> int:\n    return undefined_name_here\n"
    verdict = make_gate(root, lint).check("m.py", UNDEFINED, after)
    assert verdict.blocked


def test_findings_other_than_syntax_and_names_are_reported_not_blocking(
    root: Path,
) -> None:
    style = Finding(2, "E501", "line too long", "lint", 0, "ruff", "warning")
    lint = scripted(root, ("lint",), {"lint": contains("y = 2", style)})
    verdict = make_gate(root, lint).check("m.py", "x = 1\n", "x = 1\ny = 2\n")
    assert verdict.blocked == ""
    assert verdict.findings == [style]
    report = verdict.report()
    assert "lint: 1 open" in report
    assert "- m.py:2 ruff E501 [warning] line too long" in report
    assert "    2> y = 2" in report, "the source line around the finding"


def test_a_finding_outside_of_the_changed_lines_is_not_the_changes(root: Path) -> None:
    far = Finding(1, "E501", "line too long", "lint", 0, "ruff", "warning")
    lint = scripted(root, ("lint",), {"lint": contains("y = 2", far)})
    verdict = make_gate(root, lint).check("m.py", "x = 1\n", "x = 1\ny = 2\n")
    assert not verdict.findings


def test_the_builtin_check_is_left_out_when_a_real_linter_is_there(root: Path) -> None:
    real = scripted(root, ("lint",), {}, name="ruff_lsp")
    builtin = scripted(root, ("lint",), {}, name="ast_check")
    make_gate(root, real, builtin).check("m.py", "", "x = 1\n")
    assert real.calls
    assert not builtin.calls
    only = scripted(root, ("lint",), {}, name="ast_check")
    make_gate(root, only).check("m.py", "", "x = 1\n")
    assert only.calls


# -- types from the language server --------------------------------------------------------------------


def test_the_same_type_error_in_the_old_text_is_counted_and_not_open(
    root: Path,
) -> None:
    types = scripted(
        root, ("types",), {"types": by_text({OLD: [type_error()], NEW: [type_error()]})}
    )
    gate = make_gate(root, types)
    verdict = gate.check("a.py", OLD, NEW)
    assert not verdict.findings
    assert verdict.known_types == 1
    assert gate.pending() == []
    assert "1 type errors on the changed lines existed before" in verdict.report()


def test_a_new_type_error_is_listed_and_stays_open(root: Path) -> None:
    fresh = type_error(3, "something new", "attr")
    types = scripted(
        root,
        ("types",),
        {"types": by_text({OLD: [type_error()], NEW: [type_error(), fresh]})},
    )
    gate = make_gate(root, types)
    verdict = gate.check("a.py", OLD, NEW)
    assert verdict.findings == [fresh]
    assert verdict.known_types == 1
    assert len(gate.pending()) == 1


def test_in_strict_mode_only_a_new_type_error_stops_the_write(root: Path) -> None:
    old_only = scripted(
        root, ("types",), {"types": by_text({OLD: [type_error()], NEW: [type_error()]})}
    )
    assert (
        make_gate(root, old_only, mode="strict").check("a.py", OLD, NEW).blocked == ""
    )
    fresh = type_error(3, "something new", "attr")
    new_one = scripted(root, ("types",), {"types": by_text({OLD: [], NEW: [fresh]})})
    blocked = make_gate(root, new_one, mode="strict").check("a.py", OLD, NEW).blocked
    assert "Nothing was written (mode strict)" in blocked
    assert "something new" in blocked


def test_in_normal_mode_the_language_server_reports_but_never_blocks(
    root: Path,
) -> None:
    fresh = type_error(3, "something new", "attr")
    types = scripted(root, ("types",), {"types": by_text({OLD: [], NEW: [fresh]})})
    verdict = make_gate(root, types).check("a.py", OLD, NEW)
    assert verdict.blocked == ""
    assert verdict.findings == [fresh]


def test_a_type_error_outside_of_the_changed_lines_is_not_the_changes(
    root: Path,
) -> None:
    far = type_error(1, "elsewhere", "attr")
    types = scripted(root, ("types",), {"types": contains("", far)})
    verdict = make_gate(root, types, mode="strict").check("a.py", OLD, NEW)
    assert verdict.blocked == ""
    assert not verdict.findings


# -- mypy before the write -------------------------------------------------------------------------------


def mypy_error(line: int = 2, text: str = "Incompatible return value type") -> Finding:
    return Finding(line, "return-value", text, "type", 0, "mypy")


def test_a_type_error_mypy_did_not_see_before_stops_the_write(root: Path) -> None:
    check = scripted(root, ("check",), {"check": contains('return "no"', mypy_error())})
    seed(root, {"m.py": "x = 1\n"})
    gate = make_gate(root, check)
    verdict = gate.check("m.py", "x = 1\n", BAD_RETURN)
    assert "type errors (mypy) that were not there before" in verdict.blocked
    assert "m.py:2" in verdict.blocked
    assert verdict.pre_checked


def test_an_old_error_in_the_file_does_not_block_another_change(root: Path) -> None:
    old = BAD_RETURN + "\n\ndef fine() -> int:\n    return 1\n"
    new = BAD_RETURN + "\n\ndef fine() -> int:\n    return 2\n"
    (root / "m.py").write_text(
        old, encoding="utf-8"
    )  # the old state of the file, as mypy reads it
    check = scripted(root, ("check",), {"check": contains('return "no"', mypy_error())})
    verdict = make_gate(root, check).check("m.py", old, new)
    assert verdict.blocked == ""
    assert verdict.ran == ["check"]


def test_an_error_that_moves_to_another_line_is_still_the_old_one(root: Path) -> None:
    check = scripted(
        root,
        ("check",),
        {
            "check": lambda t: StepResult(
                findings=[mypy_error(t.splitlines().index('    return "no"') + 1)]
            )
        },
    )
    moved = "def first() -> int:\n    return 0\n\n\n" + BAD_RETURN
    (root / "m.py").write_text(BAD_RETURN, encoding="utf-8")
    assert make_gate(root, check).check("m.py", BAD_RETURN, moved).blocked == ""


def test_a_second_error_of_the_same_kind_is_new(root: Path) -> None:
    check = scripted(
        root,
        ("check",),
        {
            "check": lambda t: StepResult(
                findings=[mypy_error(2)] * t.count('return "no"')
            )
        },
    )
    twice = BAD_RETURN + '\n\ndef again() -> int:\n    return "no"\n'
    seed(root, {"m.py": BAD_RETURN})
    assert make_gate(root, check).check("m.py", BAD_RETURN, twice).blocked


def test_the_mode_off_checks_nothing(root: Path) -> None:
    check = scripted(root, ("check",), {"check": contains("", mypy_error())})
    lint = scripted(root, ("lint",), {"lint": contains("", name_error())})
    verdict = make_gate(root, check, lint, mode="off").check("m.py", "", BAD_RETURN)
    assert verdict.blocked == ""
    assert not check.calls
    assert not lint.calls


def test_a_checker_that_does_not_answer_blocks_nothing_and_says_so(root: Path) -> None:
    check = scripted(
        root,
        ("check",),
        {
            "check": lambda _t: StepResult(
                notice="mypy was stopped after 120 s (time limit); the check is missing."
            )
        },
    )
    verdict = make_gate(root, check).check("m.py", "", BAD_RETURN)
    assert verdict.blocked == ""
    assert "time limit" in verdict.report()
    assert "Note on the checks: mypy was stopped" in verdict.report()


def test_a_notice_of_a_tool_is_given_once_per_gate(root: Path) -> None:
    check = scripted(
        root, ("check",), {"check": lambda _t: StepResult(notice="mypy is slow today.")}
    )
    gate = make_gate(root, check)
    assert "mypy is slow" in gate.check("m.py", "", "x = 1\n").report()
    assert "mypy is slow" not in gate.check("m.py", "x = 1\n", "x = 2\n").report()


def test_the_mypy_check_sees_the_planned_texts_of_the_other_files(root: Path) -> None:
    seen: list[str] = []
    check = scripted(root, ("check",), {})
    original = check.check

    def spy(rels: list[str], shadow: dict[str, str] | None = None) -> StepResult:
        seen.append(str(sorted((shadow or {}).items())))
        return original(rels, shadow)

    check.check = spy  # type: ignore[method-assign]
    gate = make_gate(root, check)
    gate.planned = {"other.py": "VALUE = 1\n"}
    gate.check("m.py", "x = 1\n", "x = 2\n")
    assert "other.py" in seen[0]
    assert gate.project.options["planned"] == {
        "other.py": "VALUE = 1\n"
    }, "the adapters read it from the project"


# -- all or nothing over several files ---------------------------------------------------------------------


def two_files(root: Path) -> tuple[CodeGate, dict[str, tuple[str, str]]]:
    check = scripted(root, ("check",), {"check": contains('return "no"', mypy_error())})
    gate = make_gate(root, check)
    changes = {
        "good.py": ("x = 1\n", "x = 2\n"),
        "bad.py": ("y = 1\n", BAD_RETURN),
    }
    seed(root, {rel: before for rel, (before, _after) in changes.items()})
    return gate, changes


def test_a_batch_with_one_blocked_file_writes_nothing_to_any_file(root: Path) -> None:
    gate, changes = two_files(root)
    batch = gate.check_batch(changes)
    assert isinstance(batch, BatchVerdict)
    assert not batch.writable
    assert "all or nothing" in batch.blocked
    assert "bad.py:" in batch.blocked
    assert "good.py:" not in batch.blocked
    assert (
        batch.verdicts["good.py"].blocked == ""
    ), "its own verdict is fine, the batch is not"


def test_a_blocked_batch_leaves_no_open_findings_of_its_files(root: Path) -> None:
    gate, changes = two_files(root)
    gate.open["kept.py"] = [name_error()]
    gate.check_batch(changes)
    assert list(gate.open) == ["kept.py"], "nothing of the refused batch is reminded of"


def test_a_batch_without_a_problem_is_writable(root: Path) -> None:
    gate, _changes = two_files(root)
    batch = gate.check_batch({"a.py": ("x = 1\n", "x = 2\n"), "b.py": ("", "y = 1\n")})
    assert batch.writable
    assert batch.blocked == ""
    assert set(batch.verdicts) == {"a.py", "b.py"}


def test_a_batch_names_every_blocked_file(root: Path) -> None:
    gate, _changes = two_files(root)
    batch = gate.check_batch({"p.py": ("", "def (:\n"), "q.py": ("", BAD_RETURN)})
    assert "p.py:" in batch.blocked
    assert "q.py:" in batch.blocked


def test_the_new_file_of_a_batch_is_on_disk_while_checking_and_gone_afterwards(
    root: Path,
) -> None:
    on_disk: list[bool] = []

    def look(_text: str) -> StepResult:
        on_disk.append((root / "pkg" / "helpers.py").is_file())
        return StepResult()

    check = scripted(root, ("check",), {"check": look})
    gate = make_gate(root, check)
    batch = gate.check_batch(
        {
            "pkg/helpers.py": ("", "VALUE = 1\n"),
            "use.py": ("x = 1\n", "from pkg.helpers import VALUE\n\nx = VALUE\n"),
        }
    )
    assert batch.writable
    assert on_disk
    assert all(on_disk)
    assert not (root / "pkg").exists(), "the folder made for the check is removed again"
    assert gate.planned == {}


def test_a_refused_batch_leaves_no_new_file_behind(root: Path) -> None:
    gate, _changes = two_files(root)
    gate.check_batch({"new/mod.py": ("", BAD_RETURN)})
    assert not (root / "new").exists()


def test_a_cancelled_call_stops_between_the_steps_and_cleans_up(root: Path) -> None:
    check = scripted(root, ("check",), {})
    gate = make_gate(root, check)
    with abort.call_scope() as state:
        state.abandon()
        with pytest.raises(abort.CallCancelledError):
            gate.check_batch({"new/mod.py": ("", "x = 1\n")})
    assert not (root / "new").exists()
    assert gate.planned == {}


# -- the language server is out ---------------------------------------------------------------------------


def test_without_the_language_server_the_report_says_so_and_the_other_checks_go_on(
    root: Path,
) -> None:
    gate = CodeGate(make_gate(root).project, steps=["ty_lsp"])
    check = scripted(root, ("check",), {"check": contains('return "no"', mypy_error())})
    gate.adapters = [*gate.adapters, check]
    seed(root, {"m.py": "x = 1\n"})
    verdict = gate.check("m.py", "x = 1\n", BAD_RETURN)
    assert "type errors (mypy)" in verdict.blocked, "mypy still holds the line"
    ok = gate.check("m.py", "x = 1\n", "x = 2\n")
    assert ok.blocked == ""
    report = ok.report()
    assert "language-server checks unavailable: no language-server access" in report
    assert "types of the language server: not checked" in report
    assert check.calls, "mypy ran"


def test_the_unavailable_notice_is_in_every_report_not_just_the_first(
    root: Path,
) -> None:
    gate = CodeGate(make_gate(root).project, steps=["ty_lsp"])
    first = gate.check("m.py", "", "x = 1\n").report()
    second = gate.check("m.py", "x = 1\n", "x = 2\n").report()
    for report in (first, second):
        assert "language-server checks unavailable" in report


def test_a_gate_that_never_had_a_language_server_adapter_stays_quiet_about_it(
    root: Path,
) -> None:
    verdict = make_gate(root, scripted(root, ("lint",), {})).check(
        "m.py", "", "x = 1\n"
    )
    assert "language-server" not in verdict.report()


def test_a_server_that_does_not_answer_is_a_notice_in_every_report(root: Path) -> None:
    notice = "ty did not check m.py: language-server checks unavailable: it crashed. That says nothing about your code; the other checks go on."
    types = scripted(root, ("types",), {"types": lambda _t: StepResult(notice=notice)})
    gate = make_gate(root, types, mode="strict")
    for before, after in (("", "x = 1\n"), ("x = 1\n", "x = 2\n")):
        verdict = gate.check("m.py", before, after)
        assert verdict.blocked == ""
        assert "types-skipped" in verdict.ran
        assert "language-server checks unavailable: it crashed" in verdict.report()


def test_the_types_line_names_the_tools_that_ran(root: Path) -> None:
    types = scripted(root, ("types",), {})
    check = scripted(root, ("check",), {})
    report = make_gate(root, types, check).check("m.py", "x = 1\n", "x = 2\n").report()
    assert "types: 0 open (ty, mypy)" in report


# -- what a change removes ------------------------------------------------------------------------------


BIG = (
    "LIMIT = 3\n\n\ndef used() -> int:\n    return LIMIT\n\n\n"
    "def helper() -> int:\n    return 1\n\n\n"
    "class Box:\n    def a(self) -> int:\n        return 1\n\n    def b(self) -> int:\n        return 2\n"
)


def test_a_removed_function_is_named_in_the_report(root: Path) -> None:
    after = BIG.replace("def helper() -> int:\n    return 1\n\n\n", "")
    verdict = make_gate(root).check("m.py", BIG, after)
    assert verdict.removed == ["helper"]
    report = verdict.report()
    assert "Removed, not just changed: helper" in report
    assert "deleting code is not a fix for a rule violation" in report
    assert "removed: helper" in report, "the structure summary says it too"


def test_a_removed_class_counts_its_members_once(root: Path) -> None:
    after = BIG.partition("class Box")[0].rstrip("\n") + "\n"
    verdict = make_gate(root).check("m.py", BIG, after)
    assert verdict.removed == ["Box (with 2 members)"]


def test_a_removed_module_variable_is_named(root: Path) -> None:
    after = BIG.replace("LIMIT = 3\n\n\n", "").replace("return LIMIT", "return 3")
    verdict = make_gate(root).check("m.py", BIG, after)
    assert verdict.removed == ["variable LIMIT"]


def test_a_changed_function_is_not_called_removed(root: Path) -> None:
    after = BIG.replace("return 1\n\n\nclass", "return 11\n\n\nclass")
    verdict = make_gate(root).check("m.py", BIG, after)
    assert not verdict.removed
    assert "Removed" not in verdict.report()
    assert "Deleted code" not in verdict.report()


def test_a_renamed_function_shows_as_removed_and_added(root: Path) -> None:
    verdict = make_gate(root).check(
        "m.py", BIG, BIG.replace("def helper", "def assist")
    )
    assert verdict.removed == ["helper"]
    assert "added: assist" in verdict.report()


def test_many_deleted_lines_without_a_removed_definition_are_still_called_out(
    root: Path,
) -> None:
    body = "".join(f"    x{n} = {n}\n" for n in range(15))
    before = f"def f() -> int:\n{body}    return 1\n"
    after = "def f() -> int:\n    return 1\n"
    verdict = make_gate(root).check("m.py", before, after)
    assert not verdict.removed
    assert "Deleted code: 15 lines removed, 0 added." in verdict.report()


def test_a_finding_that_went_away_with_its_deleted_lines_is_called_out(
    root: Path,
) -> None:
    before = "def f() -> int:\n    x = 1\n    y = 2\n    return x\n"
    unused = Finding(
        3,
        "F841",
        "Local variable `y` is assigned to but never used",
        "lint",
        0,
        "ruff",
        "warning",
    )
    lint = scripted(
        root,
        ("lint",),
        {"lint": lambda t: StepResult(findings=[unused] if "y = 2" in t else [])},
    )
    after = before.replace("    y = 2\n", "")
    verdict = make_gate(root, lint).check("m.py", before, after)
    assert verdict.removal_fixed == ["F841 line 3"]
    assert "gone only because their lines were deleted: F841 line 3" in verdict.report()


def test_a_finding_fixed_by_changing_the_line_is_not_called_out(root: Path) -> None:
    unused = Finding(3, "F841", "unused", "lint", 0, "ruff", "warning")
    before = "def f() -> int:\n    x = 1\n    y = 2\n    return x\n"
    lint = scripted(
        root,
        ("lint",),
        {"lint": lambda t: StepResult(findings=[unused] if "y = 2" in t else [])},
    )
    verdict = make_gate(root, lint).check(
        "m.py", before, before.replace("y = 2", "y = 2  # kept\n    print(y)")
    )
    assert not verdict.removal_fixed


def test_the_removal_is_reported_by_a_blocked_check_too_only_when_it_passes(
    root: Path,
) -> None:
    lint = scripted(
        root, ("lint",), {"lint": contains("undefined_name_here", name_error())}
    )
    verdict = make_gate(root, lint).check("m.py", BIG, UNDEFINED)
    assert verdict.blocked, "a blocked text has no removal line: nothing is written"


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


# -- the report -------------------------------------------------------------------------------------------


def test_findings_are_sorted_errors_first_and_doubles_are_removed() -> None:
    warning = Finding(1, "W1", "warn", "lint", 0, "ruff", "warning")
    first = Finding(5, "X1", "same problem", "lint", 0, "ruff")
    second = Finding(5, "X1", "same problem", "type", 0, "ty")
    error = Finding(9, "E1", "boom", "type", 0, "ty")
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
        "x\n", "m.py", findings=[Finding(1, "ty", "text", "type", 3, "ty")]
    )
    assert verdict.finding_lines()[0] == "- m.py:1:3 ty [error] text"


def test_the_card_line_is_short() -> None:
    verdict = Verdict(
        "", "m.py", formatted="black", fixed=["isort"], ran=["lint", "types"]
    )
    assert verdict.card_line() == "Checks: formatted · autofix · lint 0 · types 0"
    assert Verdict("", "notes.md").card_line() == "Checks: none (not a Python file)"
    assert Verdict("", "m.py").card_line() == "Checks: not reformatted"


def test_new_findings_ignore_the_position() -> None:
    old = [Finding(1, "A", "t"), Finding(2, "A", "t")]
    found = [Finding(7, "A", "t"), Finding(8, "A", "t"), Finding(9, "A", "t")]
    assert [f.line for f in new_findings(found, old)] == [9]


# -- fixes and formatting -----------------------------------------------------------------------------------


def test_a_fix_is_taken_where_the_model_wrote_and_named_in_the_report(
    root: Path,
) -> None:
    fix = scripted(
        root,
        ("fix",),
        {
            "fix": lambda t: StepResult(
                text=t.replace("y=2", "y = 2"), detail="ruff fix"
            )
        },
    )
    verdict = make_gate(root, fix).check("m.py", "x = 1\n", "x = 1\ny=2\n")
    assert verdict.text == "x = 1\ny = 2\n"
    assert verdict.fixed == ["ruff fix (line 2)"]
    assert "fixed automatically: ruff fix (line 2)" in verdict.report()


def test_a_fix_elsewhere_in_the_file_is_not_applied(root: Path) -> None:
    fix = scripted(
        root,
        ("fix",),
        {"fix": lambda t: StepResult(text=t.replace("import sys\n", ""))},
    )
    before = "import sys\nx = 1\n"
    after = "import sys\nx = 1\ny = 2\n"
    verdict = make_gate(root, fix).check("m.py", before, after)
    assert verdict.text == after
    assert not verdict.fixed


def test_a_fix_that_breaks_the_syntax_is_not_applied(root: Path) -> None:
    fix = scripted(root, ("fix",), {"fix": lambda _t: StepResult(text="def (:\n")})
    verdict = make_gate(root, fix).check("m.py", "", "x = 1\n")
    assert verdict.text == "x = 1\n"


def test_a_file_that_was_not_clean_before_is_not_formatted_whole(root: Path) -> None:
    fmt = scripted(
        root,
        ("format",),
        {
            "format": lambda t: StepResult(
                text=t.replace("x=1", "x = 1"), detail="black"
            )
        },
    )
    verdict = make_gate(root, fmt).check("m.py", "x=1\ny = 2\n", "x=1\ny = 3\n")
    assert verdict.text == "x=1\ny = 3\n"
    assert not verdict.formatted


def test_a_clean_file_is_formatted_whole(root: Path) -> None:
    fmt = scripted(
        root,
        ("format",),
        {
            "format": lambda t: StepResult(
                text=t.replace("y=3", "y = 3"), detail="black"
            )
        },
    )
    verdict = make_gate(root, fmt).check("m.py", "x = 1\n", "x = 1\ny=3\n")
    assert verdict.text == "x = 1\ny = 3\n"
    assert "formatted: yes (black), do not format yourself" in verdict.report()


def test_a_formatter_that_changes_the_syntax_tree_is_ignored(root: Path) -> None:
    fmt = scripted(
        root,
        ("format",),
        {"format": lambda _t: StepResult(text="x = 2\n", detail="evil")},
    )
    verdict = make_gate(root, fmt).check("m.py", "x = 1\n", "x = 3\n")
    assert verdict.text == "x = 3\n"
    assert not verdict.formatted


def test_a_formatter_that_is_not_stable_is_a_notice(root: Path) -> None:
    def unstable(text: str) -> StepResult:
        return StepResult(
            text=text + "#\n", detail="odd"
        )  # every run changes something

    gate = make_gate(
        root, scripted(root, ("format",), {"format": unstable}, name="odd")
    )
    verdict = gate.check("m.py", "", "x = 1\n")
    assert "the formatting is not stable" in verdict.report()


# -- code the agent submits --------------------------------------------------------------------------------


def test_prepare_code_refuses_what_is_not_python(root: Path) -> None:
    gate = make_gate(root)
    with pytest.raises(ValueError, match="not valid Python"):
        gate.prepare_code("m.py", "def broken(:\n", 0)
    with pytest.raises(ValueError, match="Nothing was written"):
        gate.prepare_code("m.py", "    def broken(:\n        pass\n", 4)


def test_prepare_code_indents_to_the_target_column(root: Path) -> None:
    text, formatted, note = make_gate(root).prepare_code(
        "m.py", "def f(self):\n    return 1\n", 4
    )
    assert text == "    def f(self):\n        return 1"
    assert (formatted, note) == (False, "")


def test_prepare_code_keeps_code_that_has_the_indentation_of_the_file(
    root: Path,
) -> None:
    code = '    def f(self):\n        return """a\nb"""\n'
    text, _formatted, note = make_gate(root).prepare_code("m.py", code, 4)
    assert text == code.strip("\n")
    assert note == ""


def test_prepare_code_warns_about_multiline_strings_it_had_to_indent(
    root: Path,
) -> None:
    code = 'def f():\n    return """a\nb"""\n'
    _text, _formatted, note = make_gate(root).prepare_code("m.py", code, 4)
    assert "multi-line strings were indented" in note


def test_prepare_code_uses_the_formatter_at_the_right_depth(root: Path) -> None:
    fmt = scripted(
        root,
        ("format",),
        {
            "format": lambda t: StepResult(
                text=t.replace("(a,b)", "(a, b)"), detail="black"
            )
        },
    )
    text, formatted, _note = make_gate(root, fmt).prepare_code(
        "m.py", "def f(a,b):\n    return a\n", 4
    )
    assert formatted
    assert text.startswith("    def f(a, b):")


def test_mark_prepared_says_formatted_when_the_code_was_formatted_on_the_way_in(
    root: Path,
) -> None:
    fmt = scripted(root, ("format",), {}, name="black_api")
    gate = make_gate(root, fmt)
    verdict = Verdict("x\n", "m.py")
    gate.mark_prepared(verdict)
    assert verdict.formatted == "black_api (only the changed definition)"


# -- configuration --------------------------------------------------------------------------------------------


def test_the_gate_reads_its_table_from_the_user_configuration(
    root: Path, tmp_path: Path
) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        '[code_gate]\nmode = "strict"\nsteps = ["ast_check"]\n\n[code_gate.tools.md]\nformat = ["mdfmt", "{file}"]\nlint = "no"\n',
        encoding="utf-8",
    )
    gate = CodeGate.from_config(root, "python3", config)
    assert gate.mode == "strict"
    assert [a.name for a in gate.adapters] == ["ast_check"]
    assert gate.project.options["tools"] == {"md": {"format": ["mdfmt", "{file}"]}}
    assert gate.project.python == "python3"


def test_the_table_of_the_project_replaces_the_keys_of_the_global_one(
    root: Path, tmp_path: Path
) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        '[code_gate]\nmode = "strict"\nsteps = ["ast_check"]\n', encoding="utf-8"
    )
    gate = CodeGate.from_config(root, "python3", config, overrides={"mode": "off"})
    assert gate.mode == "off"
    assert [a.name for a in gate.adapters] == ["ast_check"]


def test_a_missing_or_broken_configuration_gives_the_defaults(
    root: Path, tmp_path: Path
) -> None:
    broken = tmp_path / "broken.toml"
    broken.write_text("[code_gate\n", encoding="utf-8")
    assert read_gate_config(broken) == {}
    assert read_gate_config(tmp_path / "missing.toml") == {}
    assert read_gate_config(None) == {}
    assert CodeGate.from_config(root, "python3", broken).mode == "normal"
    assert CodeGate(make_gate(root).project, mode="nonsense").mode == "normal"


def test_command_tools_keeps_only_well_formed_entries() -> None:
    given = {".md": {"format": ["a", "b"], "lint": [1], "other": ["x"]}, "txt": "no"}
    assert command_tools(given) == {"md": {"format": ["a", "b"]}}
    assert not command_tools(None)


def test_the_cache_folder_for_mypy_is_passed_in(root: Path, tmp_path: Path) -> None:
    gate = CodeGate.from_config(root, "python3", None, cache_dir=tmp_path / "cache")
    assert gate.project.cache_dir == tmp_path / "cache"
