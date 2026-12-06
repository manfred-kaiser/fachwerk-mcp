# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The exact text of what the agent reads: the lines of a finding, the cap, the count of the rest, the short message.

Written after a mutation test of these modules: tests that only look for a word let a changed boundary or counter live; these compare the whole text.
"""

from __future__ import annotations

import ast

from fachwerk_mcp.code.findings import Finding, new_findings, short_message
from fachwerk_mcp.code.gate_removals import describe_deleted_file, module_variables
from fachwerk_mcp.code.gate_verdict import (
    CONTEXT_FINDINGS,
    CONTEXT_LINES,
    Verdict,
    label_of,
)

SOURCE = "".join(f"line{number}\n" for number in range(1, 21))


def warning(line: int, code: str = "E501", text: str = "too long") -> Finding:
    return Finding(line, code, text, source="ruff", severity="warning", col=1)


def error(line: int, code: str = "F821", text: str = "undefined") -> Finding:
    return Finding(line, code, text, source="ruff", severity="error", col=2)


def verdict(findings: list[Finding]) -> Verdict:
    return Verdict(SOURCE, rel="a.py", findings=findings)


def test_a_finding_is_one_line_with_the_lines_around_it() -> None:
    lines = verdict([error(10)]).finding_lines()
    assert lines == [
        "- a.py:10:2 ruff F821 [error] undefined",
        "    8  line8",
        "    9  line9",
        "    10> line10",
        "    11  line11",
        "    12  line12",
    ]
    assert CONTEXT_LINES == 2


def test_the_rule_is_left_out_when_it_is_the_name_of_the_source() -> None:
    finding = Finding(3, "ruff", "broken", source="ruff", severity="error")
    assert verdict([finding]).finding_lines()[0] == "- a.py:3 ruff [error] broken"


def test_a_missing_source_is_a_question_mark_and_a_missing_file_is_the_checked_one() -> (
    None
):
    finding = Finding(1, "X1", "odd", path="b.py")
    assert verdict([finding]).finding_lines()[0] == "- b.py:1 ? X1 [error] odd"


def test_a_suggestion_follows_the_source_lines() -> None:
    finding = Finding(2, "F401", "unused", source="ruff", fix="remove it")
    lines = verdict([finding]).finding_lines()
    assert lines[-1] == "    Suggestion: remove it"
    assert lines[-2] == "    4  line4"


def test_the_source_lines_stop_at_the_edges_of_the_text() -> None:
    lines = verdict([error(1)]).finding_lines()
    assert lines[1:] == ["    1> line1", "    2  line2", "    3  line3"]
    tail = verdict([error(20)]).finding_lines()
    assert tail[1:] == ["    18  line18", "    19  line19", "    20> line20"]


def test_only_the_first_warnings_and_every_error_show_their_source_lines() -> None:
    findings = [warning(n) for n in range(1, CONTEXT_FINDINGS + 3)]
    findings.append(error(15))
    lines = verdict(findings).finding_lines()
    headed = [line for line in lines if line.startswith("- ")]
    assert len(headed) == len(findings)
    with_source = [
        i for i, line in enumerate(lines) if line.startswith("    ") and ">" in line
    ]
    # the first CONTEXT_FINDINGS warnings and the error have a marked line; the 4th and 5th warning have none
    marked = [lines[i].split(">")[0].strip() for i in with_source]
    assert marked == ["1", "2", "3", "15"]


def test_the_cap_counts_the_rest_by_rule_most_frequent_first() -> None:
    findings = [warning(n, "E501") for n in range(1, 4)]
    findings += [warning(n, "W291") for n in range(4, 6)]
    findings += [warning(6, "W605")]
    lines = verdict(findings).finding_lines(limit=1)
    assert lines[-1] == (
        "(+5 more findings, by rule: E501 (2x), W291 (2x), W605 (1x); "
        "`check` with all_findings=true shows all)"
    )


def test_the_count_by_rule_names_five_rules_and_marks_the_rest() -> None:
    findings = [warning(n, f"R{n}") for n in range(1, 9)]
    lines = verdict(findings).finding_lines(limit=1, tool="check_changed")
    assert lines[-1] == (
        "(+7 more findings, by rule: R2 (1x), R3 (1x), R4 (1x), R5 (1x), R6 (1x) ...; "
        "`check_changed` with all_findings=true shows all)"
    )


def test_exactly_as_many_findings_as_the_cap_have_no_count_line() -> None:
    findings = [warning(n) for n in range(1, 4)]
    assert not any(
        line.startswith("(+") for line in verdict(findings).finding_lines(limit=3)
    )


def test_the_label_is_hint_for_advice_and_for_type_findings_that_are_not_errors() -> (
    None
):
    assert label_of(Finding(1, "x", "t", level="advice")) == "hint"
    assert label_of(Finding(1, "x", "t", level="type", severity="warning")) == "hint"
    assert label_of(Finding(1, "x", "t", level="type", severity="error")) == "error"
    assert label_of(Finding(1, "x", "t", severity="warning")) == "warning"


def test_the_report_of_a_clean_text_is_the_checks_line() -> None:
    assert Verdict("x = 1\n", light_line="Checks: syntax ok").report() == (
        "Checks: syntax ok"
    )
    assert Verdict("x = 1\n").report() == "Checks: none (not a Python file)."


def test_the_report_names_legacy_findings_notices_and_the_note() -> None:
    report = Verdict(
        "x = 1\n",
        light_line="Checks: syntax ok",
        legacy=2,
        notices=["ty did not answer"],
        note="Syntax checked against Python 3.13.",
    ).report()
    assert report.split("\n") == [
        "Checks: syntax ok",
        "(2 existing findings in this file were there before your change; they do not block.)",
        "Note on the checks: ty did not answer",
        "Syntax checked against Python 3.13.",
    ]


def test_advice_is_headed_with_who_gave_it() -> None:
    report = Verdict(
        SOURCE,
        light_line="Checks: syntax ok",
        findings=[warning(5)],
        advice_by="ty 1.0",
    ).report()
    assert report.split("\n")[1] == (
        "Advice (ty 1.0; advice never blocks a write, you decide):"
    )


# -- short_message
def test_a_short_message_is_its_first_line_in_one_line() -> None:
    assert short_message("  Cannot  resolve\timport 'x'\n  detail: a\n") == (
        "Cannot resolve import 'x'"
    )
    assert short_message("\n\n  second line first\nthird") == "second line first"
    assert short_message("") == ""
    assert short_message("   \n ") == ""


def test_a_message_of_exactly_the_limit_is_not_cut() -> None:
    assert short_message("a" * 20, limit=20) == "a" * 20


def test_a_longer_message_is_cut_at_a_word_and_marked() -> None:
    assert short_message("alpha beta gamma delta", limit=15) == "alpha beta..."
    assert short_message("alpha beta, gamma delta", limit=17) == "alpha beta..."


def test_a_cut_inside_a_word_keeps_the_part_of_the_word_when_there_is_no_space() -> (
    None
):
    assert short_message("abcdefghijklmnop", limit=10) == "abcdefg..."


def test_a_cut_right_before_a_space_keeps_the_whole_last_word() -> None:
    assert short_message("alpha beta gamma", limit=13) == "alpha beta..."


# -- the keys of a finding
def test_the_key_of_a_finding_ignores_its_position_and_names_a_foreign_file() -> None:
    assert Finding(1, "F1", "text").key() == ("F1", "text")
    assert Finding(9, "F1", "text", path="b.py").key() == ("F1", "b.py: text")
    assert Finding(3, "F1", "text").dedupe_key() == (3, "F1")
    assert Finding(3, "", "x" * 50).dedupe_key() == (3, "x" * 40)


def test_a_second_finding_of_the_same_kind_is_new() -> None:
    old = [Finding(1, "F1", "a")]
    found = [Finding(5, "F1", "a"), Finding(9, "F1", "a"), Finding(2, "F2", "b")]
    assert new_findings(found, old) == [found[1], found[2]]


def test_the_report_shows_the_text_it_is_given_not_the_one_of_the_verdict() -> None:
    findings = [error(2)]
    report = Verdict("old1\nold2\n", rel="a.py", findings=findings).report(
        text="new1\nnew2\n"
    )
    assert "    2> new2" in report
    assert "old" not in report


def test_a_long_source_line_is_shown_up_to_140_characters() -> None:
    long = Verdict("x" * 150 + "\n", rel="a.py", findings=[error(1)])
    assert long.finding_lines()[1] == "    1> " + "x" * 140


def test_the_rules_beyond_the_cap_are_ordered_by_how_often_they_occur() -> None:
    findings = [warning(1, "A1"), warning(2, "B2"), warning(3, "B2"), warning(4, "B2")]
    findings += [warning(5, "C3"), warning(6, "C3")]
    last = verdict(findings).finding_lines(limit=0)[-1]
    assert last.startswith("(+6 more findings, by rule: B2 (3x), C3 (2x), A1 (1x);")


def test_the_default_limit_of_a_short_message_is_300_characters() -> None:
    assert short_message("a" * 300) == "a" * 300
    assert short_message("a " * 160) == "a " * 148 + "a..."


def test_a_cut_takes_trailing_punctuation_but_not_other_letters_off() -> None:
    assert short_message("abX; defghijkl", limit=10) == "abX..."
    assert short_message("ab,; : defghijkl", limit=12) == "ab..."


# -- what a deleted file held
def test_a_deleted_stub_file_is_described_by_what_it_defined() -> None:
    assert describe_deleted_file("a.pyi", "def f() -> int: ...\n") == (
        "Deleted file a.pyi (1 lines); it defined: f."
    )


def test_a_file_with_an_upper_case_suffix_is_not_read_as_python() -> None:
    assert describe_deleted_file("a.PYI", "def f(): ...\n") == (
        "Deleted file a.PYI (1 lines)."
    )


def test_the_module_variables_come_from_plain_and_annotated_assignments() -> None:
    tree = ast.parse("a = b = 1\nc: int = 2\nd: int\n(e, f) = 3, 4\ndef g(): ...\n")
    assert module_variables(tree) == {"a", "b", "c", "d", "e", "f"}
