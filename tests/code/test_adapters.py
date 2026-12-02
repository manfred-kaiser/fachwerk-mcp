# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The adapters of the write gate: black, isort, mypy through the work process, the built-in syntax checks, a configured command, and the notices."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from fachwerk_mcp.code import adapters, workers
from fachwerk_mcp.code.adapter_base import Project
from fachwerk_mcp.lsp import adapters as lsp_adapters

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _fresh_worker() -> Iterator[None]:
    yield
    workers.close_shared()


def make_project(root: Path, pyproject: str = "", **options: object) -> Project:
    if pyproject:
        (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return Project.read(root, "", options=options)


class FakeWorker:
    """Answers the calls of the adapters with a prepared answer and remembers them."""

    def __init__(self, answer: dict[str, Any]) -> None:
        """Start with the answer every call gets."""
        self.answer = answer
        self.calls: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    def call(self, op: str, *args: object, **kwargs: object) -> dict[str, Any]:
        """Remember the call and answer it."""
        self.calls.append((op, args, kwargs))
        return dict(self.answer)


@pytest.fixture
def fake_worker(monkeypatch: pytest.MonkeyPatch) -> FakeWorker:
    made = FakeWorker({})
    monkeypatch.setattr(workers, "shared_worker", lambda: made)
    return made


# -- notices ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            workers.NOT_INSTALLED,
            "black is not installed in the environment of the server",
        ),
        (workers.TIMEOUT, "black was stopped after 7 s (time limit)"),
        (workers.CANCELLED, "black was stopped because the call was cancelled"),
        (
            workers.CRASHED,
            "black: the work process crashed and is started again next time",
        ),
        ("black: bad input", "black could not check: black: bad input"),
    ],
)
def test_a_tool_that_did_not_finish_is_a_notice_in_plain_english(
    error: str, expected: str
) -> None:
    assert expected in adapters.pipeline_notice("black", error, 7)


def test_a_crash_notice_carries_the_reason() -> None:
    notice = adapters.pipeline_notice(
        "mypy",
        workers.CRASHED,
        detail="ended by signal SIGKILL (usually out of memory)",
    )
    assert "(ended by signal SIGKILL (usually out of memory))" in notice
    assert "the check is missing" in notice


def test_the_notices_name_no_language() -> None:
    for error in (
        workers.NOT_INSTALLED,
        workers.TIMEOUT,
        workers.CANCELLED,
        workers.CRASHED,
    ):
        notice = adapters.pipeline_notice("isort", error, 1)
        assert notice.isascii()


# -- black, isort ----------------------------------------------------------------------------------------------


def test_black_is_wanted_only_where_the_project_configures_it(tmp_path: Path) -> None:
    assert (
        adapters.BlackApi(make_project(tmp_path)).detect()
        == "black is not set up in the project"
    )
    configured = adapters.BlackApi(
        make_project(tmp_path, "[tool.black]\nline-length = 88\n")
    )
    assert configured.detect() == ""
    assert configured.configured()


def test_black_formats_through_the_work_process(tmp_path: Path) -> None:
    adapter = adapters.BlackApi(
        make_project(tmp_path, "[tool.black]\nline-length = 88\n")
    )
    result = adapter.format("a.py", "x=1\n")
    assert result.text == "x = 1\n"
    assert result.detail.startswith("black ")
    assert result.notice == ""


def test_a_black_error_is_a_notice_and_no_text(tmp_path: Path) -> None:
    adapter = adapters.BlackApi(make_project(tmp_path, "[tool.black]\n"))
    result = adapter.format("a.py", "def broken(:\n")
    assert result.text is None
    assert result.notice.startswith("black could not check: black:")


def test_the_answer_of_the_worker_decides_the_notice(
    tmp_path: Path, fake_worker: FakeWorker
) -> None:
    fake_worker.answer = {"error": workers.TIMEOUT, "seconds": 3.0}
    adapter = adapters.BlackApi(make_project(tmp_path, "[tool.black]\n"))
    assert "stopped after 3 s" in adapter.format("a.py", "x\n").notice
    fake_worker.answer = {"error": workers.CRASHED, "detail": "ended with status 3"}
    assert (
        "(ended with status 3)"
        in adapters.IsortApi(make_project(tmp_path, "[tool.isort]\n"))
        .fix("a.py", "x\n")
        .notice
    )


def test_isort_sorts_the_imports_and_is_wanted_only_when_configured(
    tmp_path: Path,
) -> None:
    assert (
        adapters.IsortApi(make_project(tmp_path)).detect()
        == "isort is not set up in the project"
    )
    adapter = adapters.IsortApi(
        make_project(tmp_path, "[tool.isort]\nprofile = 'black'\n")
    )
    assert adapter.detect() == ""
    result = adapter.fix("new.py", "import sys\nimport os\n")
    assert result.text == "import os\nimport sys\n"
    assert result.detail.startswith("isort ")


# -- mypy -------------------------------------------------------------------------------------------------------------


def test_mypy_findings_become_type_findings_of_the_asked_files(
    tmp_path: Path, fake_worker: FakeWorker
) -> None:
    fake_worker.answer = {
        "out": "a.py:3:5: error: Incompatible types in assignment  [assignment]\na.py:3:5: note: a note\nother.py:1:1: error: not asked  [misc]\n",
        "err": "",
        "status": 1,
        "version": "9.9",
        "without_plugins": True,
    }
    adapter = adapters.MypyApi(make_project(tmp_path, "[tool.mypy]\nstrict = true\n"))
    result = adapter.check(["a.py"], {"a.py": "candidate"})
    assert [
        (f.line, f.col, f.code, f.level, f.severity, f.source) for f in result.findings
    ] == [(3, 5, "assignment", "type", "error", "mypy")]
    assert result.detail == "mypy 9.9 (without the plugins of the configuration)"
    op, args, kwargs = fake_worker.calls[0]
    assert op == "mypy"
    assert args == (adapter.seconds,)
    assert kwargs["shadow"] == {"a.py": "candidate"}
    assert "cache_base" not in kwargs


def test_the_cache_folder_of_the_server_is_handed_to_the_work_process(
    tmp_path: Path, fake_worker: FakeWorker
) -> None:
    fake_worker.answer = {"out": "", "status": 0, "version": "1"}
    project = make_project(tmp_path, "[tool.mypy]\n")
    project.cache_dir = tmp_path / "caches"
    adapters.MypyApi(project).check(["a.py"])
    assert fake_worker.calls[0][2]["cache_base"] == str(tmp_path / "caches")
    assert "shadow" not in fake_worker.calls[0][2]


def test_a_mypy_that_could_not_check_says_so_instead_of_reporting_no_findings(
    tmp_path: Path, fake_worker: FakeWorker
) -> None:
    fake_worker.answer = {
        "out": "",
        "err": "mypy.ini: [mypy]: Unrecognized option: nonsense = 1\n",
        "status": 2,
    }
    result = adapters.MypyApi(make_project(tmp_path, "[tool.mypy]\n")).check(["a.py"])
    assert not result.findings
    assert result.notice.startswith(
        "mypy could not check: mypy.ini: [mypy]: Unrecognized option"
    )
    assert "the type check is missing" in result.notice


def test_mypy_is_wanted_only_when_configured(tmp_path: Path) -> None:
    assert (
        adapters.MypyApi(make_project(tmp_path)).detect()
        == "mypy is not set up in the project"
    )
    (tmp_path / "mypy.ini").write_text("[mypy]\n", encoding="utf-8")
    assert adapters.MypyApi(make_project(tmp_path)).detect() == ""


def test_mypy_end_to_end(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x: int = 1\n", encoding="utf-8")
    project = make_project(tmp_path, "[tool.mypy]\nstrict = true\n")
    project.python = sys.executable
    project.cache_dir = tmp_path / "caches"
    result = adapters.MypyApi(project).check(["a.py"], {"a.py": "x: int = 'text'\n"})
    assert [f.code for f in result.findings] == ["assignment"]
    assert result.notice == ""


# -- the checks without a tool -----------------------------------------------------------------------------------------


def lint(text: str, rel: str = "a.py") -> list[tuple[int, str]]:
    result = adapters.AstCheck(Project(Path(), "", {})).lint(rel, text)
    return [(f.line, f.code) for f in result.findings]


def test_a_syntax_error_is_one_finding_of_the_class_syntax() -> None:
    result = adapters.AstCheck(Project(Path(), "", {})).lint("a.py", "def broken(:\n")
    assert [(f.code, f.level, f.source) for f in result.findings] == [
        ("E999", "syntax", "ast")
    ]


def test_names_that_are_never_defined_are_found() -> None:
    assert lint("print(undefined_name)\n") == [(1, "F821")]
    assert lint("import os\nprint(os.name)\n") == []
    assert lint("def f(a, *b, **c):\n    return a, b, c, f\n") == []
    assert lint("try:\n    pass\nexcept OSError as exc:\n    print(exc)\n") == []
    assert lint("from m import *\nprint(anything)\n") == []
    assert lint("match 1:\n    case [x, *rest]:\n        print(x, rest)\n") == []


def test_imports_that_nobody_uses_are_found_except_in_init_files_and_exports() -> None:
    assert lint("import os\n") == [(1, "F401")]
    assert lint("import os\n", "pkg/__init__.py") == []
    assert lint("import os\n__all__ = ['os']\n") == []
    assert lint("from __future__ import annotations\n") == []
    assert lint("import os as os\n") == []
    assert lint("import os.path\nprint(os.name)\n") == []


def test_files_that_are_not_python_are_not_parsed() -> None:
    assert lint("not python (", "notes.md") == []


# -- a command from the user configuration --------------------------------------------------------------------------------


def tools(**by_extension: dict[str, list[str]]) -> dict[str, dict[str, list[str]]]:
    return dict(by_extension)


def test_a_command_is_wanted_only_when_the_configuration_names_one(
    tmp_path: Path,
) -> None:
    assert (
        adapters.CommandAdapter(make_project(tmp_path)).detect()
        == "no command in [code_gate.tools]"
    )
    adapter = adapters.CommandAdapter(
        make_project(tmp_path, tools=tools(txt={"format": ["cat"]}))
    )
    assert adapter.detect() == ""
    assert adapter.configured()


def test_a_configured_command_formats_and_lints(tmp_path: Path) -> None:
    upper = [
        sys.executable,
        "-c",
        "import sys; sys.stdout.write(sys.stdin.read().upper())",
    ]
    report = [
        sys.executable,
        "-c",
        "print('{file}'.split('/')[-1] + ':4:2: X1 something is wrong')",
    ]
    adapter = adapters.CommandAdapter(
        make_project(tmp_path, tools=tools(txt={"format": upper, "lint": report}))
    )
    formatted = adapter.format("a.txt", "abc\n")
    assert formatted.text == "ABC\n"
    assert formatted.detail == sys.executable
    findings = adapter.lint("a.txt", "abc\n")
    assert [(f.line, f.code, f.text, f.severity) for f in findings.findings] == [
        (4, "X1", "something is wrong", "warning")
    ]


def test_a_command_that_fails_or_does_not_exist_is_a_notice(tmp_path: Path) -> None:
    failing = [sys.executable, "-c", "raise SystemExit(3)"]
    missing = [str(tmp_path / "nothing")]
    adapter = adapters.CommandAdapter(
        make_project(tmp_path, tools=tools(txt={"format": failing, "lint": missing}))
    )
    assert adapter.format("a.txt", "abc\n").notice.startswith("Formatting with")
    assert adapter.lint("a.txt", "abc\n").notice.startswith("Checking with")


def test_an_extension_without_a_command_is_left_alone(tmp_path: Path) -> None:
    adapter = adapters.CommandAdapter(
        make_project(tmp_path, tools=tools(txt={"format": ["cat"]}))
    )
    assert adapter.format("a.rs", "x").text is None
    assert not adapter.lint("a.rs", "x").findings


# -- helpers of the gate ------------------------------------------------------------------------------------------------------


def test_a_fix_is_applied_only_where_the_model_wrote() -> None:
    before = "a\nb\nc\nd\n"
    assert adapters.fix_touches_only(before, "a\nB\nc\nd\n", {2})
    assert not adapters.fix_touches_only(before, "a\nB\nc\nD\n", {2})
    assert adapters.fix_touches_only(before, "a\nb\nnew\nc\nd\n", {2, 3})
    assert adapters.fix_touches_only(before, before, set())


def test_the_adapters_are_tried_in_a_fixed_order() -> None:
    assert [cls.__name__ for cls in adapters.adapter_classes()] == [
        "BlackApi",
        "IsortApi",
        "RuffLsp",
        "RuffCli",
        "TyLsp",
        "MypyApi",
        "BanditAdapter",
        "Flake8Adapter",
        "PylintAdapter",
        "CommandAdapter",
        "AstCheck",
    ]
    assert adapters.adapter_classes()[2] is lsp_adapters.RuffLsp


def test_the_project_knows_which_tools_it_configures(tmp_path: Path) -> None:
    assert not make_project(tmp_path).has("black", "ruff", "ty", "mypy", "isort")
    (tmp_path / "ty.toml").write_text("", encoding="utf-8")
    (tmp_path / ".ruff.toml").write_text("", encoding="utf-8")
    (tmp_path / ".isort.cfg").write_text("", encoding="utf-8")
    project = make_project(tmp_path)
    assert project.has("ty")
    assert project.has("ruff")
    assert project.has("isort")
    assert not project.has("black")
    assert make_project(tmp_path, "[tool.black]\n").has("black")
