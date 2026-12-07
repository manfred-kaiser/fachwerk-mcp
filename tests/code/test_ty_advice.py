# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The advice of ty in the write path: only new findings of a few rules, never blocking, and a ty that fails never holds a write up."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import ty_advice
from fachwerk_mcp.code.env import PythonEnv
from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.ty_advice import TyAdvice
from fachwerk_mcp.code.ty_setup import IMPORT_RULES, TySetup, inspect_ty
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp.hub import LspHub
from tests.lsp.support import fake_config, make_hub, small_limits

if TYPE_CHECKING:
    from collections.abc import Iterator

TY = shutil.which("ty", path=str(Path(sys.executable).parent))
needs_ty = pytest.mark.skipif(
    TY is None, reason="ty is not installed next to the interpreter"
)
OLD = 'x = "TYPE_ERROR"\ny = 2\n'


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "ty.toml").write_text("", encoding="utf-8")
    return folder


def fake_advice(
    root: Path, hub: LspHub, rules: tuple[str, ...] = ("invalid-assignment",)
) -> TyAdvice:
    """Return the ty step over a scripted server whose only rule is `invalid-assignment`."""
    setup = TySetup(
        root=root,
        program="/p/ty",
        origin="project interpreter",
        version="9.9.9",
        config="ty.toml",
        environment=True,
        rules=rules,
    )
    return TyAdvice(hub, setup, root)


@pytest.fixture
def hub() -> Iterator[LspHub]:
    made = make_hub()
    yield made
    made.close()


def test_a_new_finding_is_advice_and_an_old_one_is_not_reported(
    root: Path, hub: LspHub
) -> None:
    advice = fake_advice(root, hub)
    changed = advice.check("m.py", OLD, OLD.replace("y = 2", "y = 3"))
    assert not changed.findings
    assert changed.line == "ty 9.9.9, project: 0 new findings"
    brought = advice.check("m.py", "y = 2\n", OLD)
    assert [f.code for f in brought.findings] == ["invalid-assignment"]
    assert brought.findings[0].source == "ty"
    assert brought.findings[0].severity == "warning"
    assert brought.line == "ty 9.9.9, project: 1 new findings"
    assert not brought.notice


def test_a_second_finding_of_the_same_kind_is_new(root: Path, hub: LspHub) -> None:
    advice = fake_advice(root, hub)
    result = advice.check("m.py", OLD, OLD + 'z = "TYPE_ERROR"\n')
    assert len(result.findings) == 1


def test_a_read_only_check_lists_every_finding(root: Path, hub: LspHub) -> None:
    result = fake_advice(root, hub).check("m.py", OLD, OLD)
    assert len(result.findings) == 1


def test_only_the_rules_of_the_selection_are_reported(root: Path, hub: LspHub) -> None:
    advice = fake_advice(root, hub, rules=("missing-argument",))
    assert not advice.check("m.py", "", OLD).findings


def test_a_ty_that_is_not_installed_is_a_notice_and_no_finding(root: Path) -> None:
    config = lsp_config.LspConfig("ty", ("/nonexistent/ty",), role="types")
    missing = LspHub(
        {"ty": config},
        limits=small_limits(),
        python_for=lambda _r: "",
        tick_seconds=3600,
    )
    try:
        result = fake_advice(root, missing).check("m.py", "", OLD)
    finally:
        missing.close()
    assert not result.findings
    assert result.notice.startswith("ty not available:")
    assert "says nothing about your code" in result.notice


def test_a_ty_that_crashes_again_after_its_restart_is_a_switched_off_notice(
    root: Path,
) -> None:
    crashing = make_hub({"ty": fake_config("ty", "types", FAKE_CRASH_ON="m.py")})
    try:
        result = fake_advice(root, crashing).check("m.py", "", OLD)
    finally:
        crashing.close()
    assert not result.findings
    assert result.notice.startswith("ty switched off: ")
    assert "not held up" in result.notice


def test_a_ty_that_is_too_slow_is_a_timeout_notice(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hanging = make_hub({"ty": fake_config("ty", "types", FAKE_HANG_ON="m.py")})
    monkeypatch.setattr(ty_advice, "SECONDS", 0.5)
    try:
        result = fake_advice(root, hanging).check("m.py", "", OLD)
    finally:
        hanging.close()
    assert not result.findings
    assert result.notice.startswith("ty timeout: ")


def test_the_gate_adds_the_advice_to_the_report_and_never_blocks(
    root: Path, hub: LspHub
) -> None:
    gate = CodeGate(root, ty=fake_advice(root, hub))
    verdict = gate.check("m.py", "y = 2\n", OLD)
    assert verdict.blocked == ""
    assert "; ty 9.9.9, project: 1 new findings" in verdict.light_line
    assert [f.source for f in verdict.findings] == ["ty"]
    report = verdict.report()
    assert "ty 9.9.9, project" in report
    assert "invalid-assignment" in report


def test_a_ty_that_fails_never_holds_a_write_up(root: Path) -> None:
    crashing = make_hub({"ty": fake_config("ty", "types", FAKE_CRASH_ON="m.py")})
    try:
        verdict = CodeGate(root, ty=fake_advice(root, crashing)).check("m.py", "", OLD)
    finally:
        crashing.close()
    assert verdict.blocked == ""
    assert any(n.startswith("ty ") for n in verdict.notices)
    assert verdict.text == OLD


def test_without_a_ty_step_the_report_has_no_ty_part(root: Path) -> None:
    verdict = CodeGate(root).check("m.py", "", "y = 2\n")
    assert "ty" not in verdict.light_line


# -- the real ty ---------------------------------------------------------------------------------------------

CALL = "def f(a: int, b: int) -> int:\n    return a + b\n\n\n"


def real_hub(root: Path, **limits: float) -> tuple[LspHub, TySetup]:
    """Return a hub over the real ty of this environment and the setup that names it."""
    setup = inspect_ty(root, PythonEnv(sys.executable, "forced"))
    made = LspHub(
        {},
        limits=small_limits(diagnostic=15.0, **limits),
        python_for=lambda _root: sys.executable,
        server_for=lambda _root, _role: lsp_config.project_server(
            setup.program, setup.version
        ),
        tick_seconds=3600,
    )
    return made, setup


@pytest.fixture
def real(root: Path) -> Iterator[TyAdvice]:
    made, setup = real_hub(root)
    yield TyAdvice(made, setup, root)
    made.close()


@needs_ty
def test_the_real_ty_reports_a_new_missing_argument_and_not_an_old_one(
    root: Path, real: TyAdvice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
    good = CALL + "VALUE = f(1, 2)\n"
    (root / "m.py").write_text(good, encoding="utf-8")
    bad = CALL + "VALUE = f(1)\n"
    brought = real.check("m.py", good, bad)
    assert [f.code for f in brought.findings] == ["missing-argument"], brought
    assert brought.findings[0].line == 5
    assert not brought.notice
    (root / "m.py").write_text(bad, encoding="utf-8")
    again = real.check("m.py", bad, bad + "OTHER = 1\n")
    assert not again.findings
    listing = real.check("m.py", bad, bad)
    assert [f.code for f in listing.findings] == ["missing-argument"]


@needs_ty
def test_the_real_ty_reports_too_many_arguments_and_a_missing_attribute(
    root: Path, real: TyAdvice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
    text = CALL + "A = f(1, 2, 3)\nB = (1).nope_attribute\n"
    (root / "m.py").write_text(text, encoding="utf-8")
    codes = {f.code for f in real.check("m.py", text, text).findings}
    assert "too-many-positional-arguments" in codes
    assert codes & {"missing-attribute", "unresolved-attribute"}


@needs_ty
def test_many_unresolved_imports_are_said_once_as_an_environment_problem(
    root: Path, real: TyAdvice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
    text = "".join(f"import not_there_{n}\n" for n in range(12))
    (root / "m.py").write_text(text, encoding="utf-8")
    result = real.check("m.py", text, text)
    assert not [f for f in result.findings if f.code in IMPORT_RULES]
    assert (
        "ty: environment not found or incomplete, advice unreliable (12 imports"
        in result.notice
    )
    few = "import not_there_a\n"
    (root / "f.py").write_text(few, encoding="utf-8")
    assert len(real.check("f.py", few, few).findings) == 1


KEYWORD = "def f(a, b=1):\n    return a + b\n\n\n"


@needs_ty
def test_the_real_ty_reports_a_new_unknown_keyword_argument(
    root: Path, real: TyAdvice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
    good = KEYWORD + "f(1, b=2)\n"
    (root / "m.py").write_text(good, encoding="utf-8")
    brought = real.check("m.py", good, KEYWORD + "f(1, c=2)\n")
    assert [f.code for f in brought.findings] == ["unknown-argument"], brought
    assert "c" in brought.findings[0].text


@needs_ty
def test_the_real_ty_reports_the_second_call_with_the_same_message(
    root: Path, real: TyAdvice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
    old = KEYWORD + "f(1, c=2)\n"
    new = old + "f(2, c=3)\n"
    (root / "m.py").write_text(old, encoding="utf-8")
    brought = real.check("m.py", old, new)
    assert [(f.code, f.line) for f in brought.findings] == [("unknown-argument", 6)]


@needs_ty
def test_the_real_ty_names_the_new_call_when_it_stands_before_the_old_one(
    root: Path, real: TyAdvice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
    old = KEYWORD + "f(1, c=2)\n"
    new = KEYWORD + "f(9, c=9)\nf(1, c=2)\n"
    (root / "m.py").write_text(old, encoding="utf-8")
    brought = real.check("m.py", old, new)
    assert [(f.code, f.line) for f in brought.findings] == [("unknown-argument", 5)]


CALLABLE = (
    "from enum import Enum\n\n\n"
    "class Variant(Enum):\n    A = 1\n\n\n"
    "def detect(environ: dict[str, str]) -> Variant:\n    return Variant.A\n\n\n"
)


@needs_ty
def test_the_real_ty_reports_a_call_of_a_value_that_is_not_callable(
    root: Path, real: TyAdvice, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mistake of a replacement that left the old parentheses behind: `detect(env)` became `detect(env)()`."""
    monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
    old = CALLABLE + "variant = detect({})\n"
    new = CALLABLE + "variant = detect({})()\n"
    (root / "m.py").write_text(old, encoding="utf-8")
    brought = real.check("m.py", old, new)
    assert [(f.code, f.line) for f in brought.findings] == [("not-callable", 12)]
    assert "Variant" in brought.findings[0].text


@needs_ty
def test_the_real_ty_does_not_bring_back_an_old_call_of_a_value_that_is_not_callable(
    root: Path, real: TyAdvice, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Old findings are not reported again after a change elsewhere in the file (lines move, the message stays)."""
    monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
    old = CALLABLE + "variant = detect({})()\n"
    new = "# a comment that moves every line\n" + old + "other = 1\n"
    (root / "m.py").write_text(old, encoding="utf-8")
    assert not real.check("m.py", old, new).findings


# -- the three states of a ty that does not answer (real ty, real signals) ----------------------------------


def ty_group(hub: LspHub, root: Path) -> int:
    """Return the process group of the running ty of the project."""
    process = hub.client(root).process
    assert process is not None
    assert process.proc is not None
    return process.proc.pid


def reap(hub: LspHub, root: Path, kills: int, done: threading.Event) -> None:
    """Stop every ty process that comes up and kill it a moment later, `kills` times (a crash while a request is in flight)."""
    seen = 0
    last = 0
    while seen < kills and not done.is_set():
        process = hub.client(root).process
        if process is None or not process.running or process.serial == last:
            time.sleep(0.001)
            continue
        last = process.serial
        assert process.proc is not None
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.proc.pid, signal.SIGSTOP)
            time.sleep(0.3)
            os.killpg(process.proc.pid, signal.SIGKILL)
        seen += 1


@needs_ty
def test_a_ty_that_does_not_answer_in_time_is_a_timeout(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made, setup = real_hub(root)
    advice = TyAdvice(made, setup, root)
    try:
        monkeypatch.setattr(ty_advice, "SECONDS", 20.0)
        assert not advice.check("m.py", "", "y = 2\n").notice
        group = ty_group(made, root)
        monkeypatch.setattr(ty_advice, "SECONDS", 0.5)
        os.killpg(group, signal.SIGSTOP)
        try:
            result = advice.check("m.py", "", "y = 3\n")
        finally:
            os.killpg(group, signal.SIGCONT)
        assert result.notice.startswith("ty timeout: "), result.notice
    finally:
        made.close()


@needs_ty
def test_a_ty_that_dies_during_the_request_is_crashed(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made, setup = real_hub(root, degrade_after=3)
    advice = TyAdvice(made, setup, root)
    monkeypatch.setattr(ty_advice, "SECONDS", 4.0)
    done = threading.Event()
    try:
        assert not advice.check("m.py", "", "y = 2\n").notice
        # stop the running ty first: a warm ty answers within milliseconds, before the reaper has seen it
        os.killpg(ty_group(made, root), signal.SIGSTOP)
        reaper = threading.Thread(target=reap, args=(made, root, 2, done))
        reaper.start()
        result = advice.check("m.py", "", "y = 3\n")
        done.set()
        reaper.join()
        assert result.notice.startswith("ty crashed: "), result.notice
        assert not made.client(root).degraded
    finally:
        done.set()
        made.close()


@needs_ty
def test_a_ty_that_died_repeatedly_is_switched_off(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made, setup = real_hub(root)
    advice = TyAdvice(made, setup, root)
    monkeypatch.setattr(ty_advice, "SECONDS", 4.0)
    done = threading.Event()
    try:
        assert not advice.check("m.py", "", "y = 2\n").notice
        # stop the running ty first: a warm ty answers within milliseconds, before the reaper has seen it
        os.killpg(ty_group(made, root), signal.SIGSTOP)
        reaper = threading.Thread(target=reap, args=(made, root, 2, done))
        reaper.start()
        first = advice.check("m.py", "", "y = 3\n")
        done.set()
        reaper.join()
        assert first.notice.startswith("ty switched off: "), first.notice
        again = advice.check("m.py", "", "y = 4\n")
        assert again.notice == "ty advice off (see `fachwerk` with the topic `info`)"
    finally:
        done.set()
        made.close()


def test_the_notice_is_short_whole_once_and_then_one_line(root: Path) -> None:
    crashing = make_hub({"ty": fake_config("ty", "types", FAKE_CRASH_ON="m.py")})
    try:
        advice = fake_advice(root, crashing)
        first = advice.check("m.py", "", OLD).notice
        second = advice.check("m.py", "", OLD).notice
        assert first.startswith("ty switched off: ")
        assert len(first) <= 250
        assert "/" not in first
        assert "boom" not in first
        assert second == "ty advice off (see `fachwerk` with the topic `info`)"
        assert fake_advice(root, crashing).check("m.py", "", OLD).notice == second
        crashing.client(root).restart()
        assert not advice.check("a.py", "", "y = 2\n").notice
        assert advice.check("m.py", "", OLD).notice.startswith("ty ")
    finally:
        crashing.close()
