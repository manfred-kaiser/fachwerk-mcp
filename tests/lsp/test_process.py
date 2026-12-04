# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Process management with a fake language server (no real server needed)."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import pytest

from fachwerk_mcp.code import clean_env
from fachwerk_mcp.lsp import framing, process
from fachwerk_mcp.lsp.process import LspError, LspErrorKind, LspProcess
from tests.lsp.support import wait_for

if TYPE_CHECKING:
    from collections.abc import Iterator

FAKE = str(Path(__file__).parent.parent / "fixtures" / "fake_lsp_server.py")


class Launch(Protocol):
    """Starts the fake server in a mode; returns the process and the notifications nobody handled."""

    def __call__(
        self,
        mode: str = "normal",
        *,
        max_message: int = framing.MAX_MESSAGE,
        settings: dict[str, Any] | None = None,
    ) -> tuple[LspProcess, list[dict[str, Any]]]:
        """Start the server."""


@pytest.fixture
def launch(tmp_path: Path) -> Iterator[Launch]:
    started: list[LspProcess] = []

    def start(
        mode: str = "normal",
        *,
        max_message: int = framing.MAX_MESSAGE,
        settings: dict[str, Any] | None = None,
    ) -> tuple[LspProcess, list[dict[str, Any]]]:
        seen: list[dict[str, Any]] = []
        proc = LspProcess(
            [sys.executable, FAKE, mode],
            tmp_path,
            on_message=seen.append,
            max_message=max_message,
            settings=settings,
        )
        proc.start()
        started.append(proc)
        return proc, seen

    yield start
    for proc in started:
        proc.stop(grace=0.3)


def wait_ended(proc: LspProcess) -> None:
    assert wait_for(lambda: not proc.running)


def messages(seen: list[dict[str, Any]]) -> list[str]:
    """Return the texts of the `window/showMessage` notifications the fake server sent."""
    return [
        m["params"]["message"] for m in seen if m.get("method") == "window/showMessage"
    ]


def answer(seen: list[dict[str, Any]], prefix: str, rid: str) -> dict[str, Any]:
    """Return the answer the client gave to the request `rid` of the fake server, as the fake server reported it."""

    def find() -> dict[str, Any] | None:
        for text in messages(seen):
            if text.startswith(prefix + " "):
                reported: dict[str, Any] = json.loads(text.removeprefix(prefix + " "))
                if reported.get("id") == rid:
                    return reported
        return None

    assert wait_for(lambda: find() is not None)
    found = find()
    assert found is not None
    return found


# -- the basics -------------------------------------------------------------


def test_initialize_completion_and_notification(launch: Launch) -> None:
    proc, seen = launch()
    assert "capabilities" in proc.request("initialize", {})  # type: ignore[operator]
    items = proc.request("textDocument/completion", {})
    assert [i["label"] for i in items] == ["print", "pass"]  # type: ignore[attr-defined]
    assert wait_for(lambda: any(m.get("method") == "window/logMessage" for m in seen))
    proc.stop()
    assert not proc.running


def test_error_response_is_not_a_process_failure(launch: Launch) -> None:
    proc, _ = launch()
    with pytest.raises(LspError) as raised:
        proc.request("nonsense")
    assert raised.value.kind is LspErrorKind.SERVER_ERROR
    assert raised.value.code == -32601
    assert raised.value.process is proc
    assert not raised.value.process_failed
    assert proc.running


def test_timeout(launch: Launch) -> None:
    proc, _ = launch("silent")
    started = time.monotonic()
    with pytest.raises(LspError) as raised:
        proc.request("initialize", {}, timeout=0.3)
    assert time.monotonic() - started < 3
    assert raised.value.kind is LspErrorKind.TIMEOUT
    assert raised.value.process_failed
    proc.stop(grace=0.3)
    assert not proc.running


def test_cancel_event(launch: Launch) -> None:
    proc, _ = launch("silent")
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(LspError) as raised:
        proc.request("initialize", {}, timeout=5, cancel=cancel)
    assert raised.value.kind is LspErrorKind.CANCELLED
    assert not raised.value.process_failed


def test_process_ends_fails_following_request(launch: Launch) -> None:
    proc, _ = launch("die")
    proc.request("initialize", {}, timeout=5)
    wait_ended(proc)
    with pytest.raises(LspError) as raised:
        proc.request("textDocument/completion", {}, timeout=1)
    assert raised.value.kind is LspErrorKind.NOT_RUNNING
    assert raised.value.process is proc
    assert proc.exit_code == 3


def test_request_in_flight_when_the_process_dies(launch: Launch) -> None:
    proc, _ = launch("stderr")
    with pytest.raises(LspError) as raised:
        proc.request("test/crash", {}, timeout=5)
    assert raised.value.kind is LspErrorKind.EXITED
    assert raised.value.process_failed
    assert raised.value.process is proc
    wait_ended(proc)
    assert proc.exit_code == 7


def test_garbage_from_server_kills_it(launch: Launch) -> None:
    proc, _ = launch("garbage")
    proc.request("initialize", {}, timeout=5)
    wait_ended(proc)
    assert proc.error is not None


def test_oversized_announcement_kills_it(launch: Launch) -> None:
    proc, _ = launch("huge", max_message=1000)
    proc.request("initialize", {}, timeout=5)
    wait_ended(proc)
    assert "large" in (proc.error or "")


def test_outgoing_size_limit(launch: Launch) -> None:
    proc, _ = launch(max_message=100)
    with pytest.raises(LspError) as raised:
        proc.notify("x", "a" * 500)
    assert raised.value.kind is LspErrorKind.TOO_LARGE


def test_start_twice_is_refused(launch: Launch) -> None:
    proc, _ = launch()
    with pytest.raises(LspError, match="already started"):
        proc.start()


def test_stop_twice_and_exit_callback_once(tmp_path: Path) -> None:
    exits: list[int] = []
    proc = LspProcess([sys.executable, FAKE], tmp_path, on_exit=lambda: exits.append(1))
    proc.start()
    proc.request("initialize", {}, timeout=5)
    proc.stop(grace=0.5)
    proc.stop(grace=0.5)
    assert wait_for(lambda: exits == [1])
    assert not proc.running


def test_environment_is_filtered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_TEST_VARIABLE", "1")
    env = LspProcess.filtered_env({"A": "b"})
    assert "SECRET_TEST_VARIABLE" not in env
    assert env["A"] == "b"
    assert env["PATH"] == os.environ["PATH"]


def test_the_virtual_environment_of_the_server_is_not_passed_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VIRTUAL_ENV", "/server/venv")
    assert "VIRTUAL_ENV" not in LspProcess.filtered_env()
    assert (
        LspProcess.filtered_env({"VIRTUAL_ENV": "/project"})["VIRTUAL_ENV"]
        == "/project"
    )


def test_the_paths_of_the_server_are_taken_out_of_pythonpath(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    server = Path(clean_env.__file__).resolve().parents[2]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(server), str(tmp_path)]))
    assert LspProcess.filtered_env()["PYTHONPATH"] == str(tmp_path)
    monkeypatch.setenv("PYTHONPATH", str(server))
    assert "PYTHONPATH" not in LspProcess.filtered_env()


def test_extra_environment_reaches_the_command(tmp_path: Path) -> None:
    proc = LspProcess(
        [
            sys.executable,
            "-c",
            "import os,sys; sys.stderr.write(os.environ['X_EXTRA'] + '\\n')",
        ],
        tmp_path,
        extra_env={"X_EXTRA": "seen"},
    )
    proc.start()
    assert wait_for(lambda: "seen" in proc.stderr_text())
    proc.stop(grace=0.3)


# -- failure attribution ----------------------------------------------------


def test_a_failure_belongs_to_the_process_that_failed(launch: Launch) -> None:
    """An old process that times out must not take down the newer one that replaced it."""
    old, _ = launch("silent")
    new, _ = launch()
    current = new
    with pytest.raises(LspError) as raised:
        old.request("initialize", {}, timeout=0.3)
    failed = raised.value.process
    assert failed is old
    assert failed is not current
    assert raised.value.process_failed
    failed.abort("hung")
    assert wait_for(lambda: not old.running)
    assert old.error == "hung"
    assert new.running
    assert "capabilities" in new.request("initialize", {}, timeout=5)  # type: ignore[operator]
    assert new.error is None


def test_serials_tell_processes_apart(launch: Launch) -> None:
    first, _ = launch()
    second, _ = launch()
    assert first.serial != second.serial


def test_abort_keeps_the_first_reason(launch: Launch) -> None:
    proc, _ = launch("silent")
    proc.abort("first")
    proc.abort("second")
    wait_ended(proc)
    assert proc.error == "first"


# -- stderr ring buffer -----------------------------------------------------


def test_stderr_keeps_the_last_lines(launch: Launch) -> None:
    proc, _ = launch("stderr")
    proc.request("initialize", {}, timeout=5)
    assert wait_for(lambda: "stderr line 299" in proc.stderr_text())
    lines = proc.stderr_text().splitlines()
    assert len(lines) == process.STDERR_LINES
    assert lines[0] == "stderr line 100"
    assert lines[-1] == "stderr line 299"


def test_a_crash_can_be_diagnosed(launch: Launch) -> None:
    proc, _ = launch("stderr")
    proc.request("initialize", {}, timeout=5)
    with pytest.raises(LspError):
        proc.request("test/crash", {}, timeout=5)
    assert wait_for(lambda: "boom" in proc.stderr_text())
    # stderr and the end of the process are separate events: the exit code is there only when the process has ended
    assert wait_for(lambda: proc.exit_code is not None)
    text = proc.describe_failure()
    assert "exit code: 7" in text
    assert "boom" in text


def test_long_stderr_lines_are_cut(tmp_path: Path) -> None:
    code = f"import sys; sys.stderr.write('x' * {process.STDERR_LINE_LIMIT * 3} + '\\nend\\n')"
    proc = LspProcess([sys.executable, "-c", code], tmp_path)
    proc.start()
    assert wait_for(lambda: proc.stderr_text().endswith("end"))
    first = proc.stderr_text().splitlines()[0]
    assert len(first) == process.STDERR_LINE_LIMIT
    proc.stop(grace=0.3)


# -- requests of the server: dynamic registration and friends --------------


def test_dynamic_registration_is_tracked(launch: Launch) -> None:
    proc, seen = launch("register", settings={"ty": {"a": 1}})
    proc.request("initialize", {}, timeout=5)
    assert not proc.registered_methods()
    assert not proc.wait_for_registration("textDocument/diagnostic", timeout=0.2)
    proc.notify("initialized", {})
    assert proc.wait_for_registration("textDocument/diagnostic", timeout=5)
    assert proc.registered_methods() == {"textDocument/diagnostic"}
    assert proc.registration_options("textDocument/diagnostic") == [
        {"interFileDependencies": True},
    ]
    (registration,) = proc.registrations()
    assert registration.id == "diag-1"
    assert answer(seen, "response", "reg1")["result"] is None
    # the defaults for the other requests of the server
    assert answer(seen, "response", "cfg1")["result"] == [{"a": 1}, {"ty": {"a": 1}}]
    assert answer(seen, "response", "wd1")["result"] is None
    assert answer(seen, "response", "unk1")["error"]["code"] == -32601
    # the fake server withdraws the registration
    assert proc.request("test/unregister", {}, timeout=5) == "done"
    assert not proc.registered_methods()
    assert answer(seen, "response", "unreg1")["result"] is None


def test_request_handlers_answer_the_server(launch: Launch) -> None:
    proc, seen = launch("register")
    proc.set_request_handler(
        "workspace/configuration", lambda _params: [{"custom": True}]
    )

    def broken(_params: object) -> object:
        message = "handler broke"
        raise RuntimeError(message)

    proc.set_request_handler("window/workDoneProgress/create", broken)
    proc.request("initialize", {}, timeout=5)
    proc.notify("initialized", {})
    assert answer(seen, "response", "cfg1")["result"] == [{"custom": True}]
    assert answer(seen, "response", "wd1")["error"]["code"] == process.CODE_INTERNAL
    # a handler does not hide the registration
    assert proc.wait_for_registration("textDocument/diagnostic", timeout=5)
    proc.set_request_handler("workspace/configuration", None)
    assert proc.request("test/unregister", {}, timeout=5) == "done"


def test_notification_handlers_replace_on_message(launch: Launch) -> None:
    proc, seen = launch()
    got: list[object] = []
    proc.set_notification_handler("window/logMessage", got.append)
    proc.request("initialize", {}, timeout=5)
    proc.request("textDocument/completion", {}, timeout=5)
    assert wait_for(lambda: got == [{"message": "completing"}])
    assert not any(m.get("method") == "window/logMessage" for m in seen)


def test_a_failing_notification_handler_does_not_stop_the_reader(
    launch: Launch,
) -> None:
    proc, _ = launch()

    def broken(_params: object) -> None:
        message = "handler broke"
        raise RuntimeError(message)

    proc.set_notification_handler("window/logMessage", broken)
    proc.request("initialize", {}, timeout=5)
    proc.request("textDocument/completion", {}, timeout=5)
    assert "capabilities" in proc.request("initialize", {}, timeout=5)  # type: ignore[operator]


def test_watched_files_are_sent(launch: Launch) -> None:
    proc, seen = launch("register")
    proc.request("initialize", {}, timeout=5)
    proc.notify_watched_files([("file:///p/a.py", 2), ("file:///p/b.py", 3)])
    assert wait_for(lambda: any(m.startswith("watched ") for m in messages(seen)))
    text = next(m for m in messages(seen) if m.startswith("watched "))
    assert '"type": 2' in text
    assert "file:///p/b.py" in text


# -- memory -----------------------------------------------------------------


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="needs /proc")
def test_memory_of_the_process_group(launch: Launch) -> None:
    proc, _ = launch()
    proc.request("initialize", {}, timeout=5)
    assert proc.rss_kb() > 0
    assert process.group_rss_kb(2**22 + 7) == 0
    proc.stop(grace=0.3)
    assert proc.rss_kb() == 0
