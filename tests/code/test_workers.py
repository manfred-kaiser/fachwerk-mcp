# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The work process of the write gate: black, isort, mypy in a child process; crashes, time limits and cancellation are results, not errors of the server."""

# pylint: disable=protected-access
# (the tests look at the helpers of the module that explain why a process ended and how the cache folder is chosen)

from __future__ import annotations

import importlib
import io
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import abort, workers

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def worker() -> Iterator[workers.ToolWorker]:
    made = workers.ToolWorker()
    yield made
    made.close()


@pytest.fixture
def crashing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the worker start `tests/fixtures/crash_worker.py` instead of itself."""
    monkeypatch.setattr(workers, "__name__", "tests.fixtures.crash_worker")
    monkeypatch.chdir(REPO)


def project(tmp_path: Path, **files: str) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    for name, text in files.items():
        (root / name.replace("__", "/")).write_text(text, encoding="utf-8")
    return root


# -- the operations -----------------------------------------------------------------------------------------


def test_versions_name_the_installed_tools(worker: workers.ToolWorker) -> None:
    answer = worker.call("versions")
    assert set(answer) == {"black", "isort", "mypy"}
    assert all(answer.values())


def test_black_formats_with_the_configuration_of_the_project(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    root = project(tmp_path, **{"pyproject.toml": "[tool.black]\nline-length = 30\n"})
    answer = worker.call(
        "black",
        text="x = foo(aaaaaaaaaa, bbbbbbbbbb, cccccccccc)\n",
        root=str(root),
        rel="a.py",
    )
    assert (
        answer["text"]
        == "x = foo(\n    aaaaaaaaaa,\n    bbbbbbbbbb,\n    cccccccccc,\n)\n"
    )
    assert answer["version"]


def test_black_uses_the_nearest_pyproject_of_the_file(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    root = project(tmp_path, **{"pyproject.toml": "[tool.black]\nline-length = 88\n"})
    (root / "part").mkdir()
    (root / "part" / "pyproject.toml").write_text(
        "[tool.black]\nline-length = 30\n", encoding="utf-8"
    )
    text = "x = foo(aaaaaaaaaa, bbbbbbbbbb, cccccccccc)\n"
    inner = worker.call("black", text=text, root=str(root), rel="part/a.py")
    outer = worker.call("black", text=text, root=str(root), rel="a.py")
    assert inner["text"] != text
    assert outer["text"] == text


def test_black_leaves_formatted_text_alone_and_names_invalid_input(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    root = project(tmp_path)
    assert (
        worker.call("black", text="x = 1\n", root=str(root), rel="a.py")["text"]
        == "x = 1\n"
    )
    broken = worker.call("black", text="def broken(:\n", root=str(root), rel="a.py")
    assert broken["error"].startswith("black:")


def test_isort_sorts_the_imports_of_a_file_that_is_not_on_disk_yet(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    root = project(tmp_path)
    answer = worker.call(
        "isort", text="import sys\nimport os\n", root=str(root), rel="new.py"
    )
    assert answer["text"] == "import os\nimport sys\n"


def test_isort_leaves_a_file_alone_that_the_project_skips(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    root = project(
        tmp_path,
        **{
            "pyproject.toml": '[tool.isort]\nskip_glob = ["gen_*.py"]\n',
            "gen_a.py": "x = 1\n",
            "b.py": "x = 1\n",
        },
    )
    text = "import sys\nimport os\n"
    assert (
        worker.call("isort", text=text, root=str(root), rel="gen_a.py")["text"] == text
    )
    assert (
        worker.call("isort", text=text, root=str(root), rel="b.py")["text"]
        == "import os\nimport sys\n"
    )


def test_mypy_reports_findings_of_a_file(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    root = project(tmp_path, **{"a.py": "x: int = 'text'\n"})
    answer = worker.call(
        "mypy",
        seconds=120,
        paths=["a.py"],
        root=str(root),
        python="",
        cache_base=str(tmp_path / "cache"),
    )
    assert "a.py:1" in answer["out"]
    assert "[assignment]" in answer["out"]
    assert answer["status"] == 1
    assert not answer["without_plugins"]
    assert not (root / ".mypy_cache").exists(), "the cache is not kept in the project"
    assert list((tmp_path / "cache").glob("mypy-*"))


def test_mypy_sees_the_candidate_instead_of_the_file_on_disk(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    root = project(tmp_path, **{"a.py": "x: int = 1\n"})
    clean = worker.call(
        "mypy",
        seconds=120,
        paths=["a.py"],
        root=str(root),
        python="",
        cache_base=str(tmp_path / "cache"),
    )
    assert clean["status"] == 0
    shadowed = worker.call(
        "mypy",
        seconds=120,
        paths=["a.py"],
        root=str(root),
        python="",
        shadow={"a.py": "x: int = 'text'\n"},
        cache_base=str(tmp_path / "cache"),
    )
    assert "[assignment]" in shadowed["out"]
    assert (root / "a.py").read_text(encoding="utf-8") == "x: int = 1\n"


def test_mypy_runs_again_without_a_plugin_that_is_not_installed(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    config = '[tool.mypy]\nplugins = ["no_such_plugin_for_fachwerk.main"]\n'
    root = project(tmp_path, **{"pyproject.toml": config, "a.py": "x: int = 'text'\n"})
    answer = worker.call(
        "mypy",
        seconds=120,
        paths=["a.py"],
        root=str(root),
        python="",
        cache_base=str(tmp_path / "cache"),
    )
    assert answer["without_plugins"]
    assert "[assignment]" in answer["out"]


def test_mypy_does_not_stumble_over_install_types(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    config = "[mypy]\ninstall_types = True\nnon_interactive = True\n"
    root = project(tmp_path, **{"mypy.ini": config, "a.py": "x: int = 1\n"})
    answer = worker.call(
        "mypy",
        seconds=120,
        paths=["a.py"],
        root=str(root),
        python="",
        cache_base=str(tmp_path / "cache"),
    )
    assert answer["status"] == 0, answer


def test_a_configuration_copy_leaves_out_what_mypy_refuses_as_a_library(
    tmp_path: Path,
) -> None:
    root = project(
        tmp_path,
        **{"mypy.ini": "[mypy]\nstrict = True\ninstall_types = True\nplugins = a, b\n"},
    )
    folder = tmp_path / "copy"
    folder.mkdir()
    copy = workers._mypy_config_without_install(root, folder)
    assert copy is not None
    assert "install_types" not in copy.read_text(encoding="utf-8")
    assert "plugins" in copy.read_text(encoding="utf-8")
    bare = workers._mypy_config_without_install(root, folder, plugins=False)
    assert bare is not None
    assert "plugins" not in bare.read_text(encoding="utf-8")
    assert "strict = True" in bare.read_text(encoding="utf-8")
    assert workers._mypy_config_without_install(tmp_path, folder) is None


def test_the_cache_folder_is_outside_the_project_unless_the_project_names_one(
    tmp_path: Path,
) -> None:
    root = project(tmp_path)
    base = tmp_path / "caches"
    inside = workers._mypy_cache_folder(root, base)
    assert inside is not None
    assert inside.parent == base
    assert workers._mypy_cache_folder(root, base) == inside, "stable per project"
    assert workers._mypy_cache_folder(root) is not None
    (root / "mypy.ini").write_text("[mypy]\ncache_dir = /somewhere\n", encoding="utf-8")
    assert workers._mypy_cache_folder(root, base) is None


def test_a_missing_tool_is_a_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operations answer `not_installed` when the package cannot be imported."""
    real = importlib.import_module

    def refuse(name: str, *args: str) -> object:
        if name.split(".", maxsplit=1)[0] in {"black", "isort", "mypy"}:
            raise ImportError(name)
        return real(name, *args)

    monkeypatch.setattr(
        workers, "importlib", types.SimpleNamespace(import_module=refuse)
    )
    assert workers.op_black("x", str(tmp_path), "a.py") == {
        "error": workers.NOT_INSTALLED
    }
    assert workers.op_isort("x", str(tmp_path), "a.py") == {
        "error": workers.NOT_INSTALLED
    }
    assert workers.op_mypy(["a.py"], str(tmp_path), "") == {
        "error": workers.NOT_INSTALLED
    }
    assert workers.op_versions() == {"black": "", "isort": "", "mypy": ""}


def test_an_unknown_operation_and_a_wrong_argument_are_answers(
    worker: workers.ToolWorker,
) -> None:
    assert worker.call("nothing")["error"].startswith("KeyError")
    assert worker.call("versions", surprise=1)["error"].startswith("TypeError")
    assert worker.call("versions").get("black"), "the process goes on after an error"


def test_what_a_tool_prints_does_not_end_up_in_the_answer(
    worker: workers.ToolWorker, tmp_path: Path
) -> None:
    root = project(tmp_path)
    assert "text" in worker.call(
        "isort", text="import b\nimport a\n", root=str(root), rel="a.py"
    )
    assert "text" in worker.call("black", text="x=1\n", root=str(root), rel="a.py")


# -- why a process ended ------------------------------------------------------------------------------------------


def test_the_reason_names_a_signal_a_status_and_the_last_output() -> None:
    killed = workers._why_ended(-signal.SIGKILL, io.BytesIO(b"first\nlast words\n"))
    assert (
        killed
        == "ended by signal SIGKILL (usually out of memory), last output: last words"
    )
    assert workers._why_ended(-signal.SIGTERM, None) == "ended by signal SIGTERM"
    assert workers._why_ended(-250, None) == "ended by signal 250"
    assert workers._why_ended(3, io.BytesIO(b"")) == "ended with status 3"
    assert workers._why_ended(0, None) == ""
    assert workers._why_ended(None, None) == ""


def test_only_the_tail_of_a_long_standard_error_is_read() -> None:
    errors = io.BytesIO(b"x" * 5000 + b"\nthe end\n")
    assert workers._why_ended(1, errors).endswith("last output: the end")
    assert errors.closed


# -- failures -------------------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("crashing")
def test_a_process_that_dies_at_its_start_is_a_crash_with_a_reason(
    worker: workers.ToolWorker,
) -> None:
    answer = worker.call("versions")
    assert answer["error"] == workers.CRASHED
    assert "status 3" in answer["detail"]
    assert "boom: not enough memory" in answer["detail"]
    assert worker.process is None
    assert (
        worker.call("versions")["error"] == workers.CRASHED
    ), "a new process is started and fails the same way"


@pytest.mark.usefixtures("crashing")
def test_a_process_that_died_after_serving_is_replaced_once(
    worker: workers.ToolWorker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CRASH_WORKER_MODE", "second")
    first = worker.call("versions")
    assert first == {"ok": 1}
    # the second request ends the process, but it had served one: stale, so the call is repeated on a new process (which answers its first request)
    again = worker.call("versions")
    assert again == {"ok": 1}


@pytest.mark.usefixtures("crashing")
def test_a_time_limit_kills_the_process_and_the_next_call_starts_a_new_one(
    worker: workers.ToolWorker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CRASH_WORKER_MODE", "hang")
    started = time.monotonic()
    answer = worker.call("versions", seconds=0.5)
    assert answer["error"] == workers.TIMEOUT
    assert answer["seconds"] == 0.5
    assert time.monotonic() - started < 10
    assert worker.process is None


@pytest.mark.usefixtures("crashing")
def test_a_cancelled_call_stops_waiting_and_kills_the_process(
    worker: workers.ToolWorker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CRASH_WORKER_MODE", "hang")
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    started = time.monotonic()
    with abort.call_scope(cancel):
        answer = worker.call("versions", seconds=30)
    assert answer["error"] == workers.CANCELLED
    assert time.monotonic() - started < 10
    assert worker.process is None


def test_a_killed_process_is_replaced_and_the_call_works(
    worker: workers.ToolWorker,
) -> None:
    assert worker.call("versions")["black"]
    assert worker.process is not None
    os.killpg(worker.process.pid, signal.SIGKILL)
    worker.process.wait(5)
    assert worker.call("versions")["black"]


def test_close_ends_the_process_and_is_harmless_twice(
    worker: workers.ToolWorker,
) -> None:
    assert worker.call("versions")["black"]
    process = worker.process
    assert process is not None
    worker.close()
    worker.close()
    assert process.poll() is not None
    assert worker.process is None


def test_the_shared_worker_is_one_object_until_it_is_closed() -> None:
    first = workers.shared_worker()
    assert workers.shared_worker() is first
    workers.close_shared()
    assert workers.shared_worker() is not first
    workers.close_shared()


def test_the_work_process_finds_the_package_whatever_its_working_folder(
    worker: workers.ToolWorker, monkeypatch: pytest.MonkeyPatch
) -> None:
    with tempfile.TemporaryDirectory() as elsewhere:
        monkeypatch.chdir(elsewhere)
        assert worker.call("versions")["black"]


def test_the_module_can_be_run_as_the_work_process_and_ends_when_stdin_closes() -> None:
    env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
    done = subprocess.run(  # nosec B603
        [sys.executable, "-m", "fachwerk_mcp.code.workers"],
        input='{"op": "versions", "args": {}}\n',
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=env,
    )
    assert done.returncode == 0
    assert '"black"' in done.stdout
