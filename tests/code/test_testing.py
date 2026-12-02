# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Running tests: which tests a change affects, and the failures of a run with file, line and definition."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.code import testing
from tests.support.sources import PYTEST_FAILURES, unittest_output

if TYPE_CHECKING:
    from pathlib import Path


def test_target_of_is_the_dotted_module_or_the_path() -> None:
    assert testing.target_of("tests/test_x.py", dotted=True) == "tests.test_x"
    assert testing.target_of("pkg/tests/test_x.py", dotted=True) == "pkg.tests.test_x"
    assert testing.target_of("tests/test_x.py", dotted=False) == "tests/test_x.py"


def test_unittest_failures_come_with_message_test_line_and_code_line(
    tmp_path: Path,
) -> None:
    failures = testing.parse_failures(
        unittest_output(tmp_path, outside_frame=True), str(tmp_path)
    )
    assert [f.kind for f in failures] == ["FAIL", "ERROR"]
    assert failures[0].name == "test_area (tests.test_shapes.ShapeTests.test_area)"
    assert failures[0].message == "AssertionError: 3 != 3.14"
    assert failures[1].message == "ValueError: negative"
    # frames outside of the project are left out
    assert failures[1].frames == [
        ("tests/test_shapes.py", 11, "test_boom"),
        ("pkg/shapes.py", 6, "area_of_circle"),
    ]


def test_pytest_failures_are_read_too(tmp_path: Path) -> None:
    failures = testing.parse_failures(PYTEST_FAILURES, str(tmp_path))
    assert len(failures) == 1
    assert failures[0].name == "ShapeTests.test_area"
    assert failures[0].kind == "FAIL"
    assert failures[0].message == "AssertionError: 3 != 3.14"
    assert failures[0].frames == [("tests/test_shapes.py", 8, "")]


def test_a_green_run_has_no_failures(tmp_path: Path) -> None:
    assert not testing.parse_failures("Ran 1 test in 0.1s\n\nOK\n", str(tmp_path))
    assert not testing.parse_failures("", str(tmp_path))


def test_the_message_is_cut_at_200_characters(tmp_path: Path) -> None:
    output = (
        "ERROR: test_x (t.T.test_x)\n"
        "Traceback (most recent call last):\n"
        f'  File "{tmp_path}/t.py", line 1, in test_x\n'
        f"ValueError: {'x' * 300}\n"
    )
    failures = testing.parse_failures(output, str(tmp_path))
    assert len(failures) == 1
    failure = failures[0]
    assert len(failure.message) == 200


def is_test(rel: str) -> bool:
    return rel.startswith("tests/")


def owner_of(rel: str, line: int) -> str:
    return f"owner@{rel}:{line}"


def test_failures_are_rendered_with_the_test_and_the_last_code_place(
    tmp_path: Path,
) -> None:
    failures = testing.parse_failures(
        unittest_output(tmp_path, outside_frame=True), str(tmp_path)
    )
    text = testing.render_failures(failures, owner_of, is_test)
    assert text.startswith("Failures (2):")
    assert (
        "- test_area (tests.test_shapes.ShapeTests.test_area): AssertionError: 3 != 3.14"
        in text
    )
    assert "    Test: tests/test_shapes.py:8 in owner@tests/test_shapes.py:8" in text
    assert "    Code: pkg/shapes.py:6 in owner@pkg/shapes.py:6" in text
    assert text.index("test_area") < text.index("test_boom")


def test_nothing_is_rendered_for_no_failures() -> None:
    assert testing.render_failures([], owner_of, is_test) == ""


def test_a_failure_without_message_shows_its_kind() -> None:
    text = testing.render_failures([testing.Failure("t", "ERROR")], owner_of, is_test)
    assert "- t: ERROR" in text


def test_only_the_first_failures_are_shown() -> None:
    failures = [testing.Failure(f"t{n}") for n in range(testing.MAX_FAILURES + 3)]
    text = testing.render_failures(failures, owner_of, is_test)
    assert f"Failures ({len(failures)}):" in text
    assert f"t{testing.MAX_FAILURES - 1}:" in text
    assert f"t{testing.MAX_FAILURES}:" not in text
    assert text.endswith("[3 more]")


def record(
    symbols: list[tuple[str, str]], imps: list[str], uses: list[str]
) -> dict[str, object]:
    return {
        "symbols": [{"n": n, "q": q} for n, q in symbols],
        "imps": imps,
        "uses": uses,
    }


FILES = {
    "pkg/shapes.py": record(
        [("area_of_circle", "area_of_circle"), ("helper", "helper")], [], []
    ),
    "pkg/other.py": record([("helper", "helper")], [], []),
    "pkg/lonely.py": record([("alone_function", "alone_function")], [], []),
    "tests/test_shapes.py": record([], ["pkg.shapes"], []),
    "tests/test_names.py": record([], [], ["area_of_circle", "helper"]),
    "tests/test_other.py": record([], ["pkg.unrelated"], ["x"]),
}


def targets_of(rel: str) -> set[str]:
    return {rel.removesuffix(".py").replace("/", ".")}


def affected(changed: list[str]) -> dict[str, str]:
    return testing.affected_tests(FILES, changed, targets_of, is_test)


def test_the_tests_that_import_or_name_the_changed_module_are_found() -> None:
    assert affected(["pkg/shapes.py"]) == {
        "tests/test_names.py": "names area_of_circle from shapes.py",
        "tests/test_shapes.py": "imports shapes.py",
    }


def test_a_name_that_two_files_define_does_not_count() -> None:
    assert not affected(["pkg/other.py"])


def test_a_change_no_test_knows_affects_nothing() -> None:
    assert not affected(["pkg/lonely.py"])
    assert not affected(["unknown.py"])


def test_a_changed_test_runs_itself() -> None:
    assert affected(["tests/test_other.py"]) == {"tests/test_other.py": "changed"}


def test_an_import_of_a_sub_module_counts() -> None:
    files = {
        "pkg/a.py": record([], [], []),
        "tests/test_a.py": record([], ["pkg.a.deeper"], []),
    }
    found = testing.affected_tests(files, ["pkg/a.py"], targets_of, is_test)
    assert found == {"tests/test_a.py": "imports a.py"}


def test_short_names_are_not_matched_by_name() -> None:
    files = {
        "pkg/a.py": record([("run", "run")], [], []),
        "tests/test_a.py": record([], [], ["run"]),
    }
    assert not testing.affected_tests(files, ["pkg/a.py"], targets_of, is_test)


def test_methods_are_not_matched_by_name() -> None:
    files = {
        "pkg/a.py": record([("long_method", "Klass.long_method")], [], []),
        "tests/test_a.py": record([], [], ["long_method"]),
    }
    assert not testing.affected_tests(files, ["pkg/a.py"], targets_of, is_test)


COVERAGE_RUN = """\
============================= test session starts ==============================
collected 2 items

tests/test_x.py ..                                                       [100%]

================================ tests coverage ================================
_______________ coverage: platform linux, python 3.13.13-final-0 _______________

Name                  Stmts   Miss  Cover
-----------------------------------------
src/pkg/a.py             10      4    60%
-----------------------------------------
TOTAL                    10      4    60%
FAIL Required test coverage of 90% not reached. Total coverage: 60.00%
============================== 2 passed in 0.10s ===============================
"""


def test_the_coverage_table_is_left_out_but_the_verdict_stays() -> None:
    text = testing.drop_coverage_report(COVERAGE_RUN)
    assert "src/pkg/a.py" not in text
    assert "(coverage report left out)" in text
    assert "FAIL Required test coverage of 90% not reached" in text
    assert "2 passed in 0.10s" in text.splitlines()[-1]
    assert "tests/test_x.py .." in text


def test_output_without_a_coverage_table_is_unchanged() -> None:
    plain = "collected 1 item\n\n1 passed in 0.01s"
    assert testing.drop_coverage_report(plain) == plain
