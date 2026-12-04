# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The hints for the findings of ty: fix first, and the ignore comment that ty and mypy both accept (checked with the real programs)."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import ty_advice
from fachwerk_mcp.code.env import PythonEnv
from fachwerk_mcp.code.findings import Finding
from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.ty_advice import TyAdvice
from fachwerk_mcp.code.ty_hints import (
    SESSION_NOTE,
    TyHints,
    hint_for,
    statement_lines,
    type_ignores,
)
from fachwerk_mcp.code.ty_setup import inspect_ty
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp.hub import LspHub
from tests.lsp.support import small_limits

if TYPE_CHECKING:
    from collections.abc import Iterator

BIN = str(Path(sys.executable).parent)
TY = shutil.which("ty", path=BIN)
MYPY = shutil.which("mypy", path=BIN)
needs_ty = pytest.mark.skipif(TY is None, reason="ty is not installed")
REPORT = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+): (?P<level>\w+)\[(?P<rule>[\w-]+)\] (?P<text>.*)$"
)
CLASS = "class A: ...\n\n\ndef call(*args: object) -> None: ...\n\n\na = A()\n"
KEYWORD = "def f(a: int, b: int = 0) -> int:\n    return a + b\n\n\n"


def ty_findings(path: Path) -> list[Finding]:
    """Run the real ty on a file and return its errors as findings (line and column from 1)."""
    assert TY
    done = subprocess.run(  # noqa: S603
        [TY, "check", "--output-format", "concise", str(path)],
        capture_output=True,
        text=True,
        check=False,
        cwd=path.parent,
    )
    found = []
    for row in done.stdout.splitlines():
        match = REPORT.match(row)
        if match and match["level"] == "error":
            found.append(
                Finding(
                    int(match["line"]),
                    match["rule"],
                    match["text"],
                    "type",
                    int(match["col"]),
                    "ty",
                )
            )
    return found


def mypy_clean(path: Path) -> bool:
    """Return whether mypy strict has nothing to say about the file (True when mypy is not installed)."""
    if MYPY is None:
        return True
    done = subprocess.run(  # noqa: S603
        [MYPY, "--strict", "--no-incremental", str(path)],
        capture_output=True,
        text=True,
        check=False,
        cwd=path.parent,
    )
    assert done.returncode == 0, done.stdout
    return True


def only_one(path: Path, text: str) -> Finding:
    path.write_text(text, encoding="utf-8")
    found = ty_findings(path)
    assert len(found) == 1, found
    return found[0]


def proposed_line(hint: str) -> str:
    """Return the line the hint proposes (the last line of the text)."""
    return hint.splitlines()[-1].strip()


# -- recognizing ignores ---------------------------------------------------------------------------------------


def test_type_ignores_come_from_comment_tokens_and_not_from_strings() -> None:
    text = (
        'a = "# type: ignore"\n'
        "b = 1  # type: ignore\n"
        "c = 2  # type: ignore[attr-defined, misc]\n"
        "d = 3  # noqa  # type: ignore\n"
        "e = 4  # type:ignore[x]\n"
    )
    found = type_ignores(text)
    assert sorted(found) == [2, 3, 5]
    assert found[2].codes == ()
    assert found[3].codes == ("attr-defined", "misc")
    assert found[5].codes == ("x",)


def test_a_text_that_cannot_be_tokenized_has_no_ignores() -> None:
    assert not type_ignores('x = """open\n')


def test_a_statement_is_its_lines_and_a_compound_statement_is_its_header() -> None:
    text = "x = f(\n    1,\n)\nif (a and\n        b):\n    y = 1\n"
    assert list(statement_lines(text, 2)) == [1, 2, 3]
    assert list(statement_lines(text, 5)) == [4, 5]
    assert list(statement_lines(text, 6)) == [6]
    assert list(statement_lines("x = (\n", 1)) == [1]


# -- the three cases, with the real ty (and mypy strict) --------------------------------------------------------


@needs_ty
def test_a_finding_without_an_ignore_says_to_fix_the_code_first(
    tmp_path: Path,
) -> None:
    path = tmp_path / "m.py"
    finding = only_one(path, CLASS + "value = a.nope\n")
    hint = hint_for(finding, path.read_text(encoding="utf-8"))
    assert hint == (
        f"Fix the code. Add an ignore only if it cannot be fixed: `# ty: ignore[{finding.code}]`."
    )
    path.write_text(f"{CLASS}value = a.nope  # ty: ignore[{finding.code}]\n")
    assert not ty_findings(path)


@needs_ty
def test_a_line_with_a_mypy_code_gets_the_full_line_with_the_ty_comment_after_it(
    tmp_path: Path,
) -> None:
    path = tmp_path / "m.py"
    source = CLASS + "value = a.nope  # type: ignore[attr-defined]\n"
    finding = only_one(path, source)
    hint = hint_for(finding, source)
    assert hint.startswith(
        "The line already has `# type: ignore[attr-defined]`. ty does not honor the codes of other checkers (ty#2928). "
        "Fix the code if you can. Otherwise keep the ignore and add the ty comment after it:\n"
    )
    line = proposed_line(hint)
    assert (
        line
        == f"value = a.nope  # type: ignore[attr-defined]  # ty: ignore[{finding.code}]"
    )
    path.write_text(f"{CLASS}{line}\n", encoding="utf-8")
    assert not ty_findings(path)
    assert mypy_clean(path)


@needs_ty
def test_a_mypy_comment_with_more_text_keeps_it_and_the_ty_comment_stands_last(
    tmp_path: Path,
) -> None:
    path = tmp_path / "m.py"
    source = CLASS + "value = a.nope  # type: ignore[attr-defined]  # noqa: E501\n"
    finding = only_one(path, source)
    line = proposed_line(hint_for(finding, source))
    assert line.endswith(f"# noqa: E501  # ty: ignore[{finding.code}]")
    path.write_text(f"{CLASS}{line}\n", encoding="utf-8")
    assert not ty_findings(path)
    assert mypy_clean(path)


@needs_ty
def test_a_bare_ignore_on_another_line_of_the_statement_says_where_ty_looks(
    tmp_path: Path,
) -> None:
    path = tmp_path / "m.py"
    source = KEYWORD + "VALUE = f(  # type: ignore\n    1, c=2,\n)\n"
    finding = only_one(path, source)
    assert finding.line == 6
    hint = hint_for(finding, source)
    assert hint == (
        "There is a `# type: ignore` on line 5 of this statement. ty honors it only on the line it reports (6). "
        f"Fix the code if you can. Otherwise put `# ty: ignore[{finding.code}]` on line 6."
    )
    fixed = (
        KEYWORD
        + f"VALUE = f(  # type: ignore\n    1, c=2,  # ty: ignore[{finding.code}]\n)\n"
    )
    path.write_text(fixed, encoding="utf-8")
    assert not ty_findings(path)
    assert mypy_clean(path)


@needs_ty
def test_a_bare_ignore_on_the_reported_line_is_honored_and_gives_no_hint(
    tmp_path: Path,
) -> None:
    path = tmp_path / "m.py"
    path.write_text(CLASS + "value = a.nope  # type: ignore\n", encoding="utf-8")
    assert not ty_findings(path)


# -- the hint without ty ---------------------------------------------------------------------------------------


def test_a_finding_in_another_file_or_a_text_that_does_not_parse_gets_the_plain_hint() -> (
    None
):
    finding = Finding(1, "missing-argument", "m", "type", 1, "ty", "warning")
    assert hint_for(finding, "f(\n").startswith("Fix the code.")
    assert hint_for(finding, "").startswith("Fix the code.")


def test_a_ty_code_in_the_brackets_is_not_a_mypy_code() -> None:
    finding = Finding(1, "missing-argument", "m", "type", 1, "ty", "warning")
    text = "f()  # type: ignore[ty:unknown-argument]\n"
    assert hint_for(finding, text).startswith("Fix the code.")


def test_the_session_sentence_comes_once_with_the_first_hints_only() -> None:
    hints = TyHints()
    finding = Finding(1, "missing-argument", "m", "type", 1, "ty", "warning")
    first = hints.annotate([finding, finding], "f()\n")
    assert first[0].fix.startswith(SESSION_NOTE)
    assert SESSION_NOTE not in first[1].fix
    assert first[1].fix.startswith("Fix the code.")
    again = hints.annotate([finding], "f()\n")
    assert again[0].fix.startswith("Fix the code.")
    assert not hints.annotate([], "")
    other = Finding(1, "x", "m", "type", 1, "ty", "warning", path="o.py")
    assert hints.annotate([other], "")[0].fix == ""


# -- through the gate with the real ty ------------------------------------------------------------------------


@pytest.fixture
def real(tmp_path: Path) -> Iterator[TyAdvice]:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "ty.toml").write_text("", encoding="utf-8")
    setup = inspect_ty(root, PythonEnv(sys.executable, "forced"))
    hub = LspHub(
        {},
        limits=small_limits(diagnostic=15.0),
        python_for=lambda _root: sys.executable,
        server_for=lambda _root, _role: lsp_config.project_server(
            setup.program, setup.version
        ),
        tick_seconds=3600,
    )
    yield TyAdvice(hub, setup, root)
    hub.close()


@needs_ty
def test_the_report_of_the_gate_carries_the_hint_and_the_session_sentence_once(
    real: TyAdvice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
    gate = CodeGate(real.root, ty=real)
    text = KEYWORD + "f(1, c=2)\n"
    first = gate.check("m.py", "", text).report()
    assert "ty unknown-argument" in first
    assert SESSION_NOTE in first
    assert (
        "Fix the code. Add an ignore only if it cannot be fixed: `# ty: ignore[unknown-argument]`."
        in first
    )
    second = gate.check("n.py", "", text).report()
    assert "Fix the code. Add an ignore only if" in second
    assert SESSION_NOTE not in second
