# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""`run_tests` and `run_command`: never without the sandbox, what the sandbox is told, and the report of a test run."""

from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from fachwerk_mcp.code.toolbox import ToolError, running
from fachwerk_mcp.code.toolbox.running import SandboxSetup
from fachwerk_mcp.sandbox import bwrap, config, runner
from tests.sandbox.support import fake_state, program, real_state, uv_layout
from tests.support.projects import write_files
from tests.support.sources import PYTEST_FAILURES, unittest_output
from tests.toolbox.support_repo_tools import (
    build,
    init_repo,
    needs_git,
    text_of,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from fachwerk_mcp.sandbox import access
    from tests.toolbox.support_repo_tools import (
        Harness,
    )

needs_bwrap = pytest.mark.skipif(
    not real_state().available,
    reason=f"bubblewrap is not usable here: {real_state().reason}",
)

PYTEST_CONFIG = '[project]\nname = "p"\nversion = "1"\n\n[tool.pytest.ini_options]\n'
PYTEST_OUTPUT = (
    PYTEST_FAILURES
    + "=========================== 1 failed, 2 passed in 0.01s ========================\n"
)
PACKAGE = {
    "manage.py": "# manage\n",
    "pkg/__init__.py": "",
    "pkg/shapes.py": (
        "import math\n\n\ndef area_of_circle(radius):\n"
        '    if radius < 0:\n        raise ValueError("negative")\n    return math.pi * radius**2\n'
    ),
    "tests/__init__.py": "",
    "tests/test_shapes.py": (
        "import unittest\n\nfrom pkg.shapes import area_of_circle\n\n\n"
        "class ShapeTests(unittest.TestCase):\n    def test_area(self):\n"
        "        self.assertEqual(3, area_of_circle(1))\n\n    def test_boom(self):\n        area_of_circle(-1)\n"
    ),
    "tests/test_other.py": "import unittest\n\n\nclass OtherTests(unittest.TestCase):\n    def test_nothing(self):\n        self.assertTrue(True)\n",
    "tests/test_names.py": (
        "import unittest\n\n\nclass NameTests(unittest.TestCase):\n    def test_by_name(self):\n"
        "        value = area_of_circle\n        self.assertTrue(value)\n"
    ),
}


def unavailable(reason: str) -> SandboxSetup:
    """Return a setup whose sandbox cannot start."""
    return SandboxSetup(
        state=lambda _paths: bwrap.SandboxState(available=False, reason=reason)
    )


def recorder(
    answer: str = "Ran 1 test in 0s\n\nOK\n",
) -> tuple[list[str], Callable[[str], str]]:
    """Return the list of commands seen and a runner that answers every command with `answer`."""
    seen: list[str] = []

    def run(command: str) -> str:
        seen.append(command)
        return answer

    return seen, run


def spec_recorder(
    seen: list[Any], output: str = "", *, what: str = "spec"
) -> Callable[..., str]:
    """Return a stand-in for `run_project_command` that keeps the spec (or its grants) of every call and answers that the command ended well."""

    def run(_state: bwrap.SandboxState, spec: bwrap.SandboxSpec, *_rest: object) -> str:
        seen.append(spec.grants if what == "grants" else spec)
        return f"Finished with code 0.\n{output}"

    return run


def ask_once(asked: list[str], command: str) -> str:
    """Remember a question about a path outside the sandbox and allow it once."""
    asked.append(command)
    return "once"


@pytest.fixture
def box(tmp_path: Path) -> Harness:
    """Return a toolbox on a project whose test command is pytest."""
    return build(
        tmp_path / "proj", {"pyproject.toml": PYTEST_CONFIG, ".env": "SECRET_KEY=abc\n"}
    )


@pytest.fixture
def tests_box(tmp_path: Path) -> Harness:
    """Return a toolbox on a project with `manage.py` and unittest style tests."""
    return build(tmp_path / "proj", PACKAGE)


# -- the sandbox is not optional
@pytest.mark.parametrize(
    ("reason", "word"),
    [
        (bwrap.NOT_FOUND, "not installed"),
        (bwrap.NOT_USABLE, "user namespaces"),
        (bwrap.DISABLED, "switched off"),
    ],
)
def test_without_a_sandbox_both_tools_refuse_and_say_why(
    box: Harness, reason: str, word: str
) -> None:
    box.sandbox = unavailable(reason)
    marker = box.root / "ran.txt"
    calls: list[Callable[[], str]] = [
        lambda: box.run_command(f"touch {marker}"),
        box.run_tests,
    ]
    for call in calls:
        with pytest.raises(ToolError) as raised:
            call()
        text = str(raised.value)
        assert text.startswith("The command was not run.")
        assert word in text
        assert "never without it" in text
    assert not marker.exists()
    assert box.version == 0


def test_the_refusal_names_what_to_install_or_to_switch_on(box: Harness) -> None:
    box.sandbox = unavailable(bwrap.NOT_FOUND)
    with pytest.raises(ToolError, match='Install the package "bubblewrap"'):
        box.run_command("true")
    box.sandbox = unavailable(bwrap.DISABLED)
    with pytest.raises(ToolError, match=r"enabled = true in the \[sandbox\] table"):
        box.run_command("true")


def test_a_refused_run_does_not_ask_the_runner_seam_for_anything_else(
    box: Harness,
) -> None:
    box.sandbox = unavailable(bwrap.NOT_FOUND)
    assert box.runner is None
    with pytest.raises(ToolError):
        box.run_command("true")


def test_the_default_sandbox_is_the_real_one(
    box: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bool] = []

    def probe(*, enabled: bool = True, _refresh: bool = False) -> bwrap.SandboxState:
        seen.append(enabled)
        return bwrap.SandboxState(available=False, reason=bwrap.NOT_FOUND)

    monkeypatch.setattr(bwrap, "probe", probe)
    with pytest.raises(ToolError, match="not installed"):
        box.run_command("true")
    assert box.sandbox is not None
    assert seen == [True]
    box.sandbox = SandboxSetup(paths=lambda: config.SandboxPaths(enabled=False))
    with pytest.raises(ToolError):
        box.run_command("true")
    assert seen == [True, False]


def test_only_the_runner_of_the_sandbox_package_starts_commands() -> None:
    source = inspect.getsource(running)
    assert "subprocess" not in source
    assert "os.system" not in source
    assert "Popen" not in source


# -- what the sandbox is told
def test_the_command_goes_through_the_sandbox_with_the_project_as_its_folder(
    box: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = fake_state(tmp_path)
    paths = config.SandboxPaths(paths_ro=["~/data"])
    seen: list[
        tuple[bwrap.SandboxState, bwrap.SandboxSpec, str, str, bwrap.RunLimits | None]
    ] = []

    def fake(
        state: bwrap.SandboxState,
        spec: bwrap.SandboxSpec,
        python: str,
        command: str,
        limits: bwrap.RunLimits | None = None,
        _environ: object = None,
    ) -> str:
        seen.append((state, spec, python, command, limits))
        return "Finished with code 0.\nhi\n"

    monkeypatch.setattr(runner, "run_project_command", fake)
    limits = bwrap.RunLimits(timeout=5, max_output=100)
    protected = (tmp_path / "server-state",)
    box.sandbox = SandboxSetup(
        paths=lambda: paths,
        state=lambda _paths: state,
        protected=protected,
        home=tmp_path / "home",
        limits=limits,
    )
    assert box.run_command("echo hi") == "Finished with code 0.\nhi\n"
    got_state, spec, python, command, got_limits = seen[0]
    assert got_state is state
    assert spec.work_dir == box.root
    assert spec.paths is paths
    assert spec.protected == protected
    assert spec.home == tmp_path / "home"
    assert (python, command, got_limits) == (box.python, "echo hi", limits)
    assert box.version == 1


def test_files_that_look_like_credentials_are_hidden_from_the_command(
    box: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_files(box.root, {"sub/server.pem": "KEY\n", "sub/plain.txt": "text\n"})
    specs: list[bwrap.SandboxSpec] = []
    monkeypatch.setattr(runner, "run_project_command", spec_recorder(specs))
    box.sandbox = SandboxSetup(state=lambda _paths: fake_state(tmp_path))
    box.run_command("true")
    assert set(specs[0].hidden) == {".env", "sub/server.pem"}
    box.sandbox = SandboxSetup(
        state=lambda _paths: fake_state(tmp_path), hidden=("only.txt",)
    )
    box.run_command("true")
    assert specs[1].hidden == ("only.txt",)


def test_nested_credential_files_are_hidden_but_not_git_or_environments(
    box: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_files(
        box.root,
        {
            ".config/x/.env": "TOKEN=1\n",
            ".git/config": "[core]\n",
            ".venv/lib/.env": "x\n",
            "node_modules/p/.env": "x\n",
        },
    )
    specs: list[bwrap.SandboxSpec] = []
    monkeypatch.setattr(runner, "run_project_command", spec_recorder(specs))
    box.sandbox = SandboxSetup(state=lambda _paths: fake_state(tmp_path))
    box.run_command("true")
    assert set(specs[0].hidden) == {".env", ".config/x/.env"}


def test_the_git_switch_of_the_configuration_reaches_the_sandbox(
    box: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    specs: list[bwrap.SandboxSpec] = []
    monkeypatch.setattr(runner, "run_project_command", spec_recorder(specs))
    box.sandbox = SandboxSetup(state=lambda _paths: fake_state(tmp_path))
    box.run_command("true")
    box.sandbox = SandboxSetup(
        paths=lambda: config.SandboxPaths(protect_git=False),
        state=lambda _paths: fake_state(tmp_path),
    )
    box.run_command("true")
    assert [spec.protect_git for spec in specs] == [True, False]


def test_the_interpreter_of_the_project_needs_no_question_and_no_session_grant(
    box: Harness, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    box.python = uv_layout(home, box.root)
    asked: list[str] = []
    setup = SandboxSetup(
        state=lambda _paths: fake_state(tmp_path),
        home=home,
        ask=lambda _outside, command: ask_once(asked, command),
    )
    box.sandbox = setup
    answer = box.run_command("python --version")
    assert answer.startswith("Finished with code 0.")
    assert not asked
    assert not setup.grants.session


def test_an_interpreter_that_cannot_be_shown_is_refused_through_the_tool(
    box: Harness, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    box.python = str(program(home / ".ssh" / "bin" / "python", "#!/bin/sh\n"))
    box.sandbox = SandboxSetup(state=lambda _paths: fake_state(tmp_path), home=home)
    answer = box.run_command("python --version")
    assert "not possible" in answer
    assert "The command was not run" in answer
    failed = box.run_command("false")  # does not use the interpreter: it runs
    assert failed.startswith("Finished with code 1.")
    assert "Note: The interpreter of the project" in failed


# -- a path outside the sandbox
def test_a_path_outside_the_sandbox_is_asked_about_and_refused_by_default(
    box: Harness, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "data" / "a.txt").write_text("data", encoding="utf-8")
    box.sandbox = SandboxSetup(state=lambda _paths: fake_state(tmp_path), home=home)
    answer = box.run_command(f"cat {home}/data/a.txt")
    assert answer.startswith(
        "The user did not allow access to ~/data/a.txt outside the sandbox."
    )
    assert (
        "data"
        not in answer.split("outside the sandbox")[1].split("The command was not run")[
            0
        ]
    )


def test_an_allowed_path_is_shown_for_one_command_or_for_the_session(
    box: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "data" / "a.txt").write_text("data", encoding="utf-8")
    asked: list[tuple[str, str]] = []
    answers = iter(["once", "session"])

    def ask(outside: access.Outside, command: str) -> str | None:
        asked.append((outside.shown, command))
        return next(answers)

    grants: list[tuple[Path, ...]] = []
    monkeypatch.setattr(
        runner, "run_project_command", spec_recorder(grants, "ok\n", what="grants")
    )
    box.sandbox = SandboxSetup(
        state=lambda _paths: fake_state(tmp_path), home=home, ask=ask
    )
    command = f"cat {home}/data/a.txt"
    assert box.run_command(command).endswith("ok\n")
    assert (home / "data" / "a.txt").resolve() in grants[0]
    assert box.run_command(command).endswith("ok\n")
    assert box.run_command(command).endswith(
        "ok\n"
    )  # the session grant: no third question
    assert len(asked) == 2
    assert box.sandbox.grants.session


def test_a_refused_path_never_runs_the_command(box: Harness, tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id").write_text("KEY", encoding="utf-8")
    asked: list[str] = []
    box.sandbox = SandboxSetup(
        state=lambda _paths: fake_state(tmp_path),
        home=home,
        ask=lambda _outside, command: ask_once(asked, command),
    )
    answer = box.run_command(f"cat {home}/.ssh/id")
    assert "is not possible" in answer
    assert "The command was not run." in answer
    assert not asked


# -- run_command
def test_files_are_not_changed_by_scripts(box: Harness) -> None:
    for command in (
        "sed -i s/a/b/ shop/views.py",
        "python -c \"open('a','w').write('x')\"",
    ):
        answer = box.run_command(command)
        assert answer.startswith("Not run. Do not change files with scripts or sed.")
    assert box.version == 0


def test_the_runner_seam_replaces_the_sandbox(box: Harness) -> None:
    seen, run = recorder("done")
    box.runner = run
    assert box.run_command("anything") == "done"
    assert seen == ["anything"]
    assert box.version == 1
    assert box.sandbox is None  # the sandbox was never set up


def test_a_command_that_cannot_be_read_is_refused_with_a_message(
    box: Harness, tmp_path: Path
) -> None:
    box.sandbox = SandboxSetup(state=lambda _paths: fake_state(tmp_path))
    with pytest.raises(ToolError, match="quotation marks"):
        box.run_command("ls 'open")
    with pytest.raises(ToolError, match="missing or contains invalid characters"):
        box.run_command("   ")


def test_a_command_runs_in_the_project_folder_with_a_clean_environment(
    box: Harness, tmp_path: Path
) -> None:
    box.sandbox = SandboxSetup(
        state=lambda _paths: fake_state(tmp_path),
        environ={
            "PATH": os.environ.get("PATH", "/usr/bin"),
            "LEAKY_VARIABLE": "leaked-value",
        },
    )
    answer = box.run_command("pwd")
    assert answer == f"Finished with code 0.\n{box.root}\n"
    assert "leaked-value" not in box.run_command("env")


# -- run_tests
def test_run_tests_builds_the_command_and_names_the_result(box: Harness) -> None:
    seen, run = recorder("Ran 2 tests in 0.1s\n\nOK\n")
    box.runner = run
    text = box.run_tests("tests/test_x.py::test_y tests/test_z.py")
    assert seen == ["pytest tests/test_x.py::test_y tests/test_z.py"]
    assert text.startswith("Tests (pytest tests/test_x.py::test_y tests/test_z.py): OK")


def test_run_tests_names_the_interpreter_when_pytest_is_not_installed_there(
    box: Harness,
) -> None:
    folder = box.root / "venv" / "bin"
    folder.mkdir(parents=True)
    box.python = str(folder / "python")
    seen, run = recorder("OK\n")
    box.runner = run
    text = box.run_tests()
    assert "pytest is not installed in the interpreter of the project" in text
    assert str(folder / "python") in text
    assert not seen
    (folder / "pytest").write_text("", encoding="utf-8")
    box.run_tests()
    assert seen == ["pytest"]


def test_a_project_with_manage_py_gets_dotted_targets(tests_box: Harness) -> None:
    seen, run = recorder()
    tests_box.runner = run
    text = tests_box.run_tests("tests.test_x tests.test_y.Class")
    assert seen == ["python manage.py test tests.test_x tests.test_y.Class"]
    assert text.startswith(
        "Tests (python manage.py test tests.test_x tests.test_y.Class): OK"
    )


def test_a_target_may_not_carry_options_or_shell_syntax(box: Harness) -> None:
    box.runner = recorder()[1]
    for target in ("x; rm -rf /", "--rootdir=/", "a b | c", "$(id)"):
        with pytest.raises(ToolError, match="target may only contain names"):
            box.run_tests(target)


def test_a_project_without_a_test_command_says_so(tmp_path: Path) -> None:
    box = build(tmp_path / "proj", {"pyproject.toml": '[project]\nname = "p"\n'})
    box.runner = recorder()[1]
    assert box.run_tests().startswith("The project has no recognizable test command")


def test_no_result_line_is_reported_as_such(box: Harness) -> None:
    box.runner = recorder("something odd\n")[1]
    assert box.run_tests().startswith("Tests (pytest): no result recognized")


def test_run_tests_puts_the_failures_in_front_of_the_output(tests_box: Harness) -> None:
    tests_box.runner = lambda _command: unittest_output(tests_box.root)
    report = tests_box.run_tests()
    assert "Failures (2):" in report
    assert (
        "- test_area (tests.test_shapes.ShapeTests.test_area): AssertionError: 3 != 3.14"
        in report
    )
    assert "Test: tests/test_shapes.py:8 in ShapeTests.test_area" in report
    assert "Code: pkg/shapes.py:6 in area_of_circle" in report
    assert report.index("Failures") < report.index("Traceback")
    assert "FAILED (failures=1, errors=1)" in report.splitlines()[0]


def test_pytest_failures_are_read_too(box: Harness) -> None:
    box.runner = lambda _command: PYTEST_OUTPUT
    report = box.run_tests()
    assert (
        report.splitlines()[0]
        == "Tests (pytest): =========================== 1 failed, 2 passed in 0.01s ========================"
    )
    assert "Failures (1):" in report
    assert "- ShapeTests.test_area: AssertionError: 3 != 3.14" in report


def test_a_green_run_has_no_failure_section(tests_box: Harness) -> None:
    tests_box.runner = recorder("Ran 1 test in 0.1s\n\nOK\n")[1]
    assert "Failures" not in tests_box.run_tests()


def test_a_long_report_is_cut(tests_box: Harness) -> None:
    tests_box.runner = recorder("OK\n" + "x" * 20000)[1]
    report = tests_box.run_tests()
    assert len(report) < running.TESTS_LIMIT + 200
    assert "more" in report.splitlines()[-1] or len(report) <= running.TESTS_LIMIT


@pytest.fixture
def changed_box(tests_box: Harness) -> Harness:
    """Return the tests project as a repository where `pkg/shapes.py` changed since the last commit."""
    init_repo(tests_box)
    path = tests_box.root / "pkg" / "shapes.py"
    path.write_text(
        text_of(tests_box, "pkg/shapes.py")
        + "\n\ndef perimeter_of_circle(radius):\n    return 2 * radius\n",
        encoding="utf-8",
    )
    tests_box.index.build()
    return tests_box


@needs_git
def test_only_the_tests_that_import_or_name_the_changed_module_run(
    changed_box: Harness,
) -> None:
    seen, run = recorder("Ran 2 tests in 0s\n\nOK\n")
    changed_box.runner = run
    report = changed_box.run_tests(changed=True)
    assert len(seen) == 1
    assert "tests.test_shapes" in seen[0]
    assert "tests.test_names" in seen[0]
    assert "test_other" not in seen[0]
    assert "Affected by the changes:" in report
    assert "tests/test_shapes.py (imports shapes.py)" in report
    assert "tests/test_names.py (names area_of_circle from shapes.py)" in report


@needs_git
def test_a_change_no_test_knows_says_so_and_runs_nothing(tests_box: Harness) -> None:
    init_repo(tests_box)
    write_files(tests_box.root, {"pkg/lonely.py": "X = 1\n"})
    tests_box.index.build()
    tests_box.runner = lambda _command: pytest.fail("no test should run")
    assert tests_box.run_tests(changed=True).startswith(
        "No tests affected: 1 changed Python files, no test imports them or names their definitions."
    )


@needs_git
def test_changed_tests_run_themselves_and_a_target_wins(tests_box: Harness) -> None:
    init_repo(tests_box)
    path = tests_box.root / "tests" / "test_other.py"
    path.write_text(
        path.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8"
    )
    tests_box.index.build()
    seen, run = recorder()
    tests_box.runner = run
    tests_box.run_tests(changed=True)
    tests_box.run_tests("tests.test_shapes", changed=True)
    assert seen == [
        "python manage.py test tests.test_other",
        "python manage.py test tests.test_shapes",
    ]


@needs_git
def test_run_tests_without_a_sandbox_is_refused_even_for_changed_tests(
    changed_box: Harness,
) -> None:
    changed_box.sandbox = unavailable(bwrap.NOT_FOUND)
    with pytest.raises(ToolError, match="not installed"):
        changed_box.run_tests(changed=True)


# -- the real sandbox
def run_real(box: Harness, command: str, **setup: object) -> str:
    """Run a command in the real bubblewrap sandbox."""
    box.sandbox = SandboxSetup(**setup)  # type: ignore[arg-type]  # keyword arguments of the tests
    return box.run_command(command)


@needs_bwrap
def test_a_command_runs_in_bubblewrap_and_may_write_only_in_the_project(
    box: Harness,
) -> None:
    assert run_real(box, "echo hello") == "Finished with code 0.\nhello\n"
    assert run_real(box, "touch made.txt").startswith("Finished with code 0.")
    assert (box.root / "made.txt").is_file()
    outside = "/usr/made-by-the-sandbox"
    answer = run_real(box, f"touch {outside}")
    assert answer.startswith("Finished with code 1.")
    assert not Path(outside).exists()
    assert box.version == 3


@needs_bwrap
def test_the_sandbox_has_no_network(box: Harness) -> None:
    answer = run_real(box, "cat /proc/net/dev")
    names = {line.split(":")[0].strip() for line in answer.splitlines() if ":" in line}
    assert names <= {"lo"}


@needs_bwrap
def test_credential_files_of_the_project_are_empty_inside_the_sandbox(
    box: Harness,
) -> None:
    write_files(box.root, {"sub/server.pem": "PRIVATE\n"})
    for hidden in (".env", "sub/server.pem"):
        answer = run_real(box, f"cat {hidden}")
        assert "SECRET_KEY" not in answer
        assert "PRIVATE" not in answer
    assert "SECRET_KEY" in text_of(box, ".env")


FAKE_PYTEST = "#!/bin/sh\ncat <<'EOF'\n" + PYTEST_OUTPUT + "EOF\nexit 1\n"


def fake_environment(box: Harness) -> Path:
    """Give the project a virtual environment whose `pytest` is a script that fails; return its `bin` folder."""
    binary = box.root / ".venv" / "bin"
    binary.mkdir(parents=True)
    (box.root / ".venv" / "pyvenv.cfg").write_text(
        "home = /usr/bin\n", encoding="utf-8"
    )
    (binary / "activate").write_text("# activate\n", encoding="utf-8")
    (binary / "pytest").write_text(FAKE_PYTEST, encoding="utf-8")
    (binary / "pytest").chmod(0o755)
    (binary / "python").symlink_to(sys.executable)
    box.python = str(binary / "python")
    return binary


@needs_bwrap
def test_run_tests_runs_the_test_command_of_the_environment_in_the_sandbox(
    box: Harness,
) -> None:
    fake_environment(box)
    box.sandbox = SandboxSetup()
    report = box.run_tests()
    assert report.splitlines()[0].startswith("Tests (pytest): ==")
    assert "1 failed, 2 passed" in report.splitlines()[0]
    assert "Failures (1):" in report
    assert "Finished with code 1." in report


@needs_bwrap
def test_an_interpreter_below_the_home_folder_starts_in_the_sandbox(
    box: Harness, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    box.python = uv_layout(home, box.root)
    answer = run_real(box, "python --version", home=home)
    assert answer == "Finished with code 0.\nFAKE-INTERPRETER --version\n"


@needs_bwrap
@needs_git
def test_run_tests_of_a_project_with_git_keeps_caches_writable_and_git_read_only(
    box: Harness, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    box.python = uv_layout(home, box.root)
    program(
        box.root / ".venv" / "bin" / "pytest",
        "#!/bin/sh\n"
        "mkdir -p .pytest_cache .mypy_cache pkg/__pycache__\n"
        "touch .pytest_cache/x .mypy_cache/y pkg/__pycache__/z made.txt\n"
        "touch .git/hooks/pre-commit 2>/dev/null && echo HOOK-PLANTED\n"
        "git status --short >/dev/null || echo GIT-READ-FAILED\n"
        "echo '==== 1 passed ===='\n",
    )
    init_repo(box)
    box.sandbox = SandboxSetup(home=home)
    report = box.run_tests()
    assert report.splitlines()[0] == "Tests (pytest): ==== 1 passed ===="
    assert "HOOK-PLANTED" not in report
    assert "GIT-READ-FAILED" not in report
    assert (box.root / ".pytest_cache" / "x").is_file()
    assert (box.root / ".mypy_cache" / "y").is_file()
    assert (box.root / "made.txt").is_file()
    assert not (box.root / ".git" / "hooks" / "pre-commit").exists()


@needs_bwrap
def test_nested_credentials_of_the_project_are_empty_in_the_real_sandbox(
    box: Harness,
) -> None:
    write_files(box.root, {".config/x/.env": "TOKEN=abc\n"})
    assert "TOKEN" not in run_real(box, "cat .config/x/.env")
    assert "TOKEN=abc" in text_of(box, ".config/x/.env")
