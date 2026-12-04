# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The client of one language server, against the scripted fake server: documents, pull and push diagnostics, freshness, restarts, crashes."""

# pylint: disable=protected-access
# (the tests provoke the failure bookkeeping of the client directly)

from __future__ import annotations

import os
import signal
import threading
import time
from typing import TYPE_CHECKING, Any

import pytest

from fachwerk_mcp.code.abort import CallCancelledError, call_scope
from fachwerk_mcp.lsp.client import (
    Cause,
    Limits,
    LspClient,
    LspUnavailableError,
    selector_matches,
)
from fachwerk_mcp.lsp.config import LspConfig
from fachwerk_mcp.lsp.process import LspError, LspErrorKind, LspProcess
from fachwerk_mcp.toolsets.code.runtime import CALL_SECONDS
from tests.lsp.support import make_client, methods, read_log, small_limits, wait_for

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "a.py").write_text("x = 1\n", encoding="utf-8")
    return folder.resolve()


@pytest.fixture
def clients() -> Iterator[list[LspClient]]:
    made: list[LspClient] = []
    yield made
    for client in made:
        client.close(wait=1)


def start(clients: list[LspClient], root: Path, **env: str) -> LspClient:
    client = make_client(root, **env)  # type: ignore[arg-type]  # the keys are FAKE_* variables, never `limits`
    clients.append(client)
    return client


def diagnostics(client: LspClient, rel: str, text: str) -> list[dict[str, Any]]:
    with client.document(rel, text) as uri:
        return client.diagnostics_of(uri)


# -- candidate checking ---------------------------------------------------------------------------


def test_pull_diagnostics_of_a_candidate_text(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    items = diagnostics(client, "a.py", "ok = 1\nbad = TYPE_ERROR\n")
    assert [(i["range"]["start"]["line"], i["code"]) for i in items] == [
        (1, "invalid-assignment")
    ]
    assert (
        client.capabilities.get("diagnosticProvider") is None
    ), "ty announces pull only dynamically"
    assert client.live


def test_the_registration_of_pull_with_a_null_selector_is_accepted() -> None:
    assert selector_matches(
        {"documentSelector": None, "identifier": "ty"}, "file:///p/a.py"
    )
    assert selector_matches(None, "file:///p/a.py")
    assert selector_matches(
        {"documentSelector": [{"language": "python"}]}, "file:///p/a.py"
    )
    assert not selector_matches(
        {"documentSelector": [{"language": "rust"}]}, "file:///p/a.py"
    )
    assert not selector_matches(
        {"documentSelector": [{"pattern": "**/*.rs"}]}, "file:///p/a.py"
    )


def test_a_server_with_static_pull_is_asked_without_waiting_for_a_registration(
    clients: list[LspClient],
    root: Path,
) -> None:
    client = start(clients, root, FAKE_PULL="static")
    started = time.monotonic()
    assert len(diagnostics(client, "a.py", "bad = TYPE_ERROR\n")) == 1
    assert time.monotonic() - started < 2


def test_a_push_only_server_is_waited_for_and_the_late_push_of_a_closed_document_is_not_the_answer(
    clients: list[LspClient],
    root: Path,
) -> None:
    client = start(clients, root, FAKE_PULL="none")
    assert diagnostics(client, "a.py", "ok = 1\n") == []
    # the empty push for the closed document of the first check must not stand for the second one
    items = diagnostics(client, "a.py", "bad = TYPE_ERROR\n")
    assert [i["code"] for i in items] == ["invalid-assignment"]


def test_the_document_is_closed_again_also_when_the_check_fails(
    clients: list[LspClient],
    root: Path,
    tmp_path: Path,
) -> None:
    log = tmp_path / "log.jsonl"
    client = start(clients, root, FAKE_LOG=str(log), FAKE_HANG_ON="hang.py")
    client.limits.diagnostic = 0.4
    with (
        pytest.raises(LspUnavailableError),
        client.document("hang.py", "x = 1\n") as uri,
    ):
        client.diagnostics_of(uri)
    assert client.open_documents == set()
    assert wait_for(lambda: methods(log).count("textDocument/didClose") == 1)
    with pytest.raises(RuntimeError):
        fail_inside_a_document(client)
    assert client.open_documents == set()
    assert wait_for(lambda: methods(log).count("textDocument/didClose") == 2)


def fail_inside_a_document(client: LspClient) -> None:
    """Open a document and fail inside the block (the document must be closed all the same)."""
    msg = "the caller's block fails"
    with client.document("a.py", "x = 1\n"):
        assert client.open_documents
        raise RuntimeError(msg)


def test_a_candidate_is_opened_with_its_text_and_overlays_are_opened_with_it(
    clients: list[LspClient],
    root: Path,
    tmp_path: Path,
) -> None:
    log = tmp_path / "log.jsonl"
    client = start(clients, root, FAKE_LOG=str(log))
    with client.document("a.py", "A = 2\n", overlay={"b.py": "B = 3\n"}):
        pass
    assert wait_for(lambda: methods(log).count("textDocument/didClose") == 2)
    opened = {
        m["params"]["textDocument"]["uri"].rsplit("/", 1)[1]: m["params"][
            "textDocument"
        ]["text"]
        for m in read_log(log)
        if m["method"] == "textDocument/didOpen"
    }
    assert opened == {"a.py": "A = 2\n", "b.py": "B = 3\n"}


def test_a_single_failed_pull_does_not_switch_pull_off(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root, FAKE_FAIL_ONCE="1")
    with pytest.raises(LspUnavailableError) as raised:
        diagnostics(client, "a.py", "bad = TYPE_ERROR\n")
    assert not raised.value.degraded
    assert client.live, "an error answer is no crash"
    assert len(diagnostics(client, "a.py", "bad = TYPE_ERROR\n")) == 1


# -- freshness --------------------------------------------------------------------------------------------


def test_changes_on_disk_are_announced_before_the_next_check(
    clients: list[LspClient],
    root: Path,
    tmp_path: Path,
) -> None:
    log = tmp_path / "log.jsonl"
    client = start(clients, root, FAKE_LOG=str(log))
    diagnostics(client, "a.py", "x = 1\n")
    (root / "new.py").write_text("n = 1\n", encoding="utf-8")
    (root / "a.py").write_text("x = 22\n", encoding="utf-8")
    diagnostics(client, "a.py", "x = 1\n")
    watched = [
        m["params"]["changes"]
        for m in read_log(log)
        if m["method"] == "workspace/didChangeWatchedFiles"
    ]
    flat = {
        (c["uri"].rsplit("/", 1)[1], c["type"]) for changes in watched for c in changes
    }
    assert flat == {("new.py", 1), ("a.py", 2)}
    (root / "new.py").unlink()
    diagnostics(client, "a.py", "x = 1\n")
    watched = [
        c
        for m in read_log(log)
        if m["method"] == "workspace/didChangeWatchedFiles"
        for c in m["params"]["changes"]
    ]
    assert ("new.py", 3) in {(c["uri"].rsplit("/", 1)[1], c["type"]) for c in watched}


def test_a_quiet_disk_sends_no_notification(
    clients: list[LspClient], root: Path, tmp_path: Path
) -> None:
    log = tmp_path / "log.jsonl"
    client = start(clients, root, FAKE_LOG=str(log))
    diagnostics(client, "a.py", "x = 1\n")
    diagnostics(client, "a.py", "x = 2\n")
    assert "workspace/didChangeWatchedFiles" not in methods(log)


def test_writes_of_the_tool_are_announced_and_not_reported_twice(
    clients: list[LspClient],
    root: Path,
    tmp_path: Path,
) -> None:
    log = tmp_path / "log.jsonl"
    client = start(clients, root, FAKE_LOG=str(log))
    diagnostics(client, "a.py", "x = 1\n")
    (root / "a.py").write_text("x = 3\n", encoding="utf-8")
    client.announce([("a.py", 2)])
    assert wait_for(lambda: "workspace/didChangeWatchedFiles" in methods(log))
    diagnostics(client, "a.py", "x = 1\n")
    assert methods(log).count("workspace/didChangeWatchedFiles") == 1


@pytest.mark.parametrize(
    "name", ["pyproject.toml", "ty.toml", "ruff.toml", ".ruff.toml"]
)
def test_a_changed_configuration_file_restarts_the_server(
    clients: list[LspClient],
    root: Path,
    name: str,
) -> None:
    (root / name).write_text("# one\n", encoding="utf-8")
    client = start(clients, root)
    diagnostics(client, "a.py", "x = 1\n")
    first = client.process
    assert first is not None
    (root / name).write_text("# two, a longer text\n", encoding="utf-8")
    diagnostics(client, "a.py", "x = 1\n")
    assert client.process is not first
    assert client.live
    assert name in client.last_restart_reason
    assert client.crash_count == 0, "a restart on purpose is no crash"


def test_a_new_or_deleted_configuration_file_restarts_the_server(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    diagnostics(client, "a.py", "x = 1\n")
    first = client.process
    (root / "ty.toml").write_text("# new\n", encoding="utf-8")
    diagnostics(client, "a.py", "x = 1\n")
    second = client.process
    assert second is not first
    (root / "ty.toml").unlink()
    diagnostics(client, "a.py", "x = 1\n")
    assert client.process is not second
    assert "deleted" in client.last_restart_reason


def test_a_changed_environment_restarts_the_server(
    clients: list[LspClient], root: Path, tmp_path: Path
) -> None:
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("", encoding="utf-8")
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    site = venv / "lib" / "python3.13" / "site-packages"
    site.mkdir(parents=True)
    client = make_client(root, python=str(venv / "bin" / "python"))
    clients.append(client)
    diagnostics(client, "a.py", "x = 1\n")
    first = client.process
    diagnostics(client, "a.py", "x = 1\n")
    assert client.process is first, "nothing changed"
    (site / "newpackage").mkdir()
    time.sleep(0.01)
    diagnostics(client, "a.py", "x = 1\n")
    assert client.process is not first
    assert "environment" in client.last_restart_reason
    # another interpreter is a change too
    second = client.process
    client.python = str(venv / "bin" / "python3")
    diagnostics(client, "a.py", "x = 1\n")
    assert client.process is not second
    assert "interpreter" in client.last_restart_reason


# -- crashes ----------------------------------------------------------------------------------------------


def crash_env(tmp_path: Path, times: int) -> dict[str, str]:
    return {
        "FAKE_CRASH_ON": "crash.py",
        "FAKE_CRASH_TIMES": str(times),
        "FAKE_CRASH_FILE": str(tmp_path / "crashes"),
    }


def test_a_crash_is_restarted_once_and_the_second_crash_switches_the_checks_off(
    clients: list[LspClient],
    root: Path,
    tmp_path: Path,
) -> None:
    client = start(clients, root, **crash_env(tmp_path, 2))
    assert diagnostics(client, "a.py", "x = 1\n") == []
    # first crash: the request fails, the server is lost
    with pytest.raises(LspUnavailableError) as first:
        diagnostics(client, "crash.py", "x = 1\n")
    assert first.value.retry
    assert not client.degraded
    assert wait_for(lambda: not client.live)
    # restart: the next call starts a new server that works for other files
    assert diagnostics(client, "a.py", "bad = TYPE_ERROR\n")
    assert client.live
    # second crash within the window: degraded
    with pytest.raises(LspUnavailableError):
        diagnostics(client, "crash.py", "x = 1\n")
    assert wait_for(lambda: client.degraded)
    assert "crashed" in client.degraded_reason
    assert (
        "boom: crash number 2" in client.degraded_reason
    ), "the end of stderr is part of the reason"
    with pytest.raises(LspUnavailableError) as degraded:
        diagnostics(client, "a.py", "x = 1\n")
    assert degraded.value.degraded
    assert "language-server checks unavailable" in degraded.value.text()
    assert (
        "boom" not in degraded.value.text()
    ), "the text is short, the details are in the status"
    assert len(degraded.value.text()) < 250
    assert not client.live, "nothing is started while the checks are off"


def test_two_crashes_far_apart_do_not_switch_the_checks_off(
    clients: list[LspClient], root: Path, tmp_path: Path
) -> None:
    client = start(clients, root, **crash_env(tmp_path, 2))
    client.limits.crash_window = 0.3
    with pytest.raises(LspUnavailableError):
        diagnostics(client, "crash.py", "x = 1\n")
    assert wait_for(lambda: client.crash_count == 1)
    time.sleep(0.5)
    with pytest.raises(LspUnavailableError):
        diagnostics(client, "crash.py", "x = 1\n")
    assert wait_for(lambda: client.crash_count == 1)
    assert not client.degraded
    assert diagnostics(client, "a.py", "x = 1\n") == []


def test_restart_ends_the_degraded_state(
    clients: list[LspClient], root: Path, tmp_path: Path
) -> None:
    client = start(clients, root, **crash_env(tmp_path, 2))
    for _ in range(2):
        with pytest.raises(LspUnavailableError):
            diagnostics(client, "crash.py", "x = 1\n")
        wait_for(lambda: not client.live)
    assert wait_for(lambda: client.degraded)
    client.restart()
    assert not client.degraded
    assert client.live
    assert client.crash_count == 0
    assert diagnostics(client, "a.py", "bad = TYPE_ERROR\n")


def test_the_failure_of_an_old_process_never_stops_a_newer_one(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    diagnostics(client, "a.py", "x = 1\n")
    old = client.process
    assert old is not None
    client.restart()
    new = client.process
    assert new is not None
    assert new is not old
    for kind in (
        LspErrorKind.TIMEOUT,
        LspErrorKind.TIMEOUT,
        LspErrorKind.EXITED,
        LspErrorKind.NOT_RUNNING,
    ):
        client._note_failure(LspError("late", kind=kind, process=old))
    assert client.process is new
    assert new.running
    assert client.crash_count == 0
    assert not client.degraded
    assert diagnostics(client, "a.py", "bad = TYPE_ERROR\n")


def test_the_late_exit_of_a_stopped_process_is_no_crash(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    diagnostics(client, "a.py", "x = 1\n")
    old = client.process
    assert old is not None
    client.stop()
    assert wait_for(lambda: not old.running)
    time.sleep(0.2)
    assert client.crash_count == 0
    assert diagnostics(client, "a.py", "x = 1\n") == []
    assert client.crash_count == 0


def test_a_server_that_is_killed_from_outside_is_started_again(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    diagnostics(client, "a.py", "x = 1\n")
    old = client.process
    assert old is not None
    assert old.proc is not None
    os.killpg(old.proc.pid, signal.SIGKILL)
    assert wait_for(lambda: client.crash_count == 1)
    assert diagnostics(client, "a.py", "bad = TYPE_ERROR\n")
    assert client.process is not old
    assert not client.degraded


def test_requests_without_an_answer_do_not_condemn_a_server_that_answers_a_probe(
    clients: list[LspClient], root: Path, tmp_path: Path
) -> None:
    log = tmp_path / "log.jsonl"
    client = start(clients, root, FAKE_HANG_ON="hang.py", FAKE_LOG=str(log))
    client.limits.diagnostic = 0.3
    client.limits.request = 0.3
    diagnostics(client, "a.py", "x = 1\n")
    old = client.process
    assert old is not None
    for _ in range(4):
        with pytest.raises(LspUnavailableError) as raised:
            diagnostics(client, "hang.py", "x = 1\n")
        assert raised.value.cause == Cause.TIMEOUT
        assert not raised.value.retry
    assert client.process is old, "a server that answers the probe is only slow"
    assert old.running
    assert client.crash_count == 0
    assert not client.degraded
    assert not old._pending, "a request that timed out is forgotten"
    assert methods(log).count("$/cancelRequest") == 4, "each one is cancelled"
    assert diagnostics(client, "a.py", "bad = TYPE_ERROR\n")


def test_a_server_that_answers_nothing_is_replaced_and_that_is_no_crash(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root, FAKE_HANG_ON="hang.py")
    client.limits.diagnostic = 0.3
    client.limits.request = 0.3
    client.limits.probe = 0.3
    diagnostics(client, "a.py", "x = 1\n")
    old = client.process
    assert old is not None
    assert old.proc is not None
    os.killpg(old.proc.pid, signal.SIGSTOP)
    with pytest.raises(LspUnavailableError):
        diagnostics(client, "a.py", "x = 2\n")
    assert client.process is old, "one timeout does not condemn the server"
    with pytest.raises(LspUnavailableError) as raised:
        diagnostics(client, "a.py", "x = 3\n")
    assert raised.value.cause == Cause.TIMEOUT
    assert client.process is None
    assert not old.running
    assert "probe" in client.last_restart_reason
    assert client.crash_count == 0
    assert not client.degraded
    assert diagnostics(client, "a.py", "bad = TYPE_ERROR\n")
    assert client.process is not old


def test_the_cool_down_ends_the_switching_off(
    clients: list[LspClient], root: Path, tmp_path: Path
) -> None:
    client = start(clients, root, **crash_env(tmp_path, 2))
    client.limits.cooldown = 0.4
    for _ in range(2):
        with pytest.raises(LspUnavailableError):
            diagnostics(client, "crash.py", "x = 1\n")
        wait_for(lambda: not client.live)
    assert wait_for(lambda: client.degraded)
    with pytest.raises(LspUnavailableError) as off:
        diagnostics(client, "a.py", "x = 1\n")
    assert off.value.cause == Cause.SWITCHED_OFF
    assert len(off.value.text()) < 250
    assert "boom" not in off.value.text()
    assert wait_for(lambda: not client.degraded)
    assert not client.degraded_reason
    assert diagnostics(client, "a.py", "bad = TYPE_ERROR\n")
    assert client.live


def test_the_request_limits_stay_below_the_limit_of_a_call() -> None:
    limits = Limits()
    assert limits.request < CALL_SECONDS
    assert limits.diagnostic * limits.cold_factor < CALL_SECONDS
    assert limits.probe < limits.request


def test_a_program_that_cannot_start_is_a_message(tmp_path: Path, root: Path) -> None:
    client = LspClient(
        LspConfig("ty", (str(tmp_path / "no-such-program"),), role="types"), root
    )
    with pytest.raises(LspUnavailableError) as raised:
        client.request("textDocument/hover", {})
    assert "no-such-program" in str(raised.value)


# -- cancellation -------------------------------------------------------------------------------------------


def test_a_cancelled_call_stops_waiting_for_the_server(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root, FAKE_HANG_ON="hang.py")
    client.limits.diagnostic = 30
    diagnostics(client, "a.py", "x = 1\n")
    cancel = threading.Event()
    result: dict[str, object] = {}

    def work() -> None:
        with call_scope(cancel):
            started = time.monotonic()
            try:
                diagnostics(client, "hang.py", "x = 1\n")
            except CallCancelledError as exc:
                result["error"] = exc
            result["seconds"] = time.monotonic() - started

    thread = threading.Thread(target=work)
    thread.start()
    time.sleep(0.5)
    assert thread.is_alive()
    cancel.set()
    thread.join(5)
    assert not thread.is_alive()
    assert isinstance(result["error"], CallCancelledError)
    assert client.open_documents == set()
    assert client.crash_count == 0, "a cancelled request is no failure of the server"


def test_a_call_waits_for_the_client_and_gives_up_when_cancelled(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    diagnostics(client, "a.py", "x = 1\n")
    cancel = threading.Event()
    seen: list[BaseException] = []
    holding = threading.Event()
    release = threading.Event()

    def hold() -> None:
        with client.session():
            holding.set()
            release.wait(5)

    def wait_for_it() -> None:
        with call_scope(cancel):
            try:
                with client.session():
                    pass
            except CallCancelledError as exc:
                seen.append(exc)

    first = threading.Thread(target=hold)
    first.start()
    holding.wait(5)
    second = threading.Thread(target=wait_for_it)
    second.start()
    time.sleep(0.4)
    cancel.set()
    second.join(5)
    release.set()
    first.join(5)
    assert len(seen) == 1


def test_try_stop_leaves_a_busy_client_alone(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    diagnostics(client, "a.py", "x = 1\n")
    with client.session():
        results: list[bool] = []
        thread = threading.Thread(target=lambda: results.append(client.try_stop()))
        thread.start()
        thread.join(5)
        assert results == [False]
        assert client.live
    assert client.try_stop()
    assert not client.live
    assert not client.try_stop(), "nothing to stop"


def test_the_idle_stop_respects_the_time_of_the_last_use(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    diagnostics(client, "a.py", "x = 1\n")
    assert not client.try_stop(if_idle_for=60)
    assert client.try_stop(if_idle_for=0)


def test_status_says_what_an_operator_wants_to_know(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root, FAKE_ENCODING="utf-8")
    diagnostics(client, "a.py", "x = 1\n")
    status = client.status()
    assert status["running"] is True
    assert status["degraded"] is False
    assert status["position_encoding"] == "utf-8"
    assert status["server"] == "ty"
    assert status["role"] == "types"


def test_limits_can_be_small_for_tests() -> None:
    assert small_limits(crash_window=1.5).crash_window == 1.5


def test_settle_waits_for_a_failure_that_is_still_being_counted(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    with client._settled:  # simulates a failure that is being counted
        client._settling = 1
    finished = threading.Event()

    def wait() -> None:
        client.settle(timeout=5)
        finished.set()

    waiter = threading.Thread(target=wait)
    waiter.start()
    assert not finished.wait(0.2)
    with client._settled:  # simulates a failure that is being counted
        client._settling = 0
        client._settled.notify_all()
    waiter.join(5)
    assert finished.is_set()


def test_settle_gives_up_after_the_timeout(
    clients: list[LspClient], root: Path
) -> None:
    client = start(clients, root)
    client._settling = 1
    started = time.monotonic()
    client.settle(timeout=0.1)
    assert time.monotonic() - started < 2
    client._settling = 0


def test_a_virtual_environment_of_the_project_is_handed_to_the_server(
    root: Path, tmp_path: Path
) -> None:
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("", encoding="utf-8")
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    client = make_client(root, python=str(venv / "bin" / "python"))
    assert client._environment()["VIRTUAL_ENV"] == str(venv)


def test_a_project_without_a_virtual_environment_gets_none(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIRTUAL_ENV", "/server/venv")
    for python in ("", "/usr/bin/python3"):
        client = make_client(root, python=python)
        assert "VIRTUAL_ENV" not in client._environment()
        assert "VIRTUAL_ENV" not in LspProcess.filtered_env(client._environment())
