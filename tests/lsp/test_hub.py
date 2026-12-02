# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The hub: one server per (root, role), the global budget with least-recently-used stop, the idle timer, vanished roots, worktrees."""

# pylint: disable=protected-access
# (the tests look at the timer thread of the hub)

from __future__ import annotations

import shutil
import threading
import time
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp.client import LspUnavailableError
from fachwerk_mcp.lsp.hub import LspHub
from tests.lsp.support import fake_config, git, methods, small_limits, wait_for

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


def folder(base: Path, name: str) -> Path:
    path = base / name
    path.mkdir()
    (path / "a.py").write_text("x = 1\n", encoding="utf-8")
    return path.resolve()


def make_hub(**options: object) -> LspHub:
    configs = {
        "ty": fake_config("ty", "types", source=lsp_config.SOURCE_BUNDLED),
        "ruff": fake_config("ruff", "lint", source=lsp_config.SOURCE_BUNDLED),
    }
    options.setdefault("limits", small_limits())
    options.setdefault("python_for", lambda _root: "")
    return LspHub(configs, **options)  # type: ignore[arg-type]


@pytest.fixture
def hub() -> Iterator[LspHub]:
    made = make_hub(tick_seconds=3600)
    yield made
    made.close()


def check(hub: LspHub, root: Path, role: str = "types") -> None:
    answer = hub.operations(root, role).diagnostics("a.py", "x = 1\n")
    assert answer.ok, answer.unavailable


def test_one_client_per_root_and_role(hub: LspHub, tmp_path: Path) -> None:
    first, second = folder(tmp_path, "one"), folder(tmp_path, "two")
    assert hub.client(first, "types") is hub.client(first, "types")
    assert hub.client(first, "types") is not hub.client(first, "lint")
    assert hub.client(first, "types") is not hub.client(second, "types")
    assert hub.client(first, "types").name == "ty"
    assert hub.client(first, "lint").name == "ruff"


def test_a_role_without_a_server_and_a_missing_program_are_messages(
    tmp_path: Path,
) -> None:
    root = folder(tmp_path, "p")
    with make_hub() as empty:
        assert empty.configured("types")
        assert not empty.configured("docs")
        with pytest.raises(LspUnavailableError, match="no language server"):
            empty.client(root, "docs")
    broken = LspHub({"ty": fake_config("ty", "types")}, python_for=lambda _r: "")
    broken.configs["ty"] = lsp_config.LspConfig(
        "ty", (str(tmp_path / "nothing"),), role="types"
    )
    with pytest.raises(LspUnavailableError, match="was not found"):
        broken.client(root, "types")
    assert "was not found" in broken.problem("types")
    broken.close()


def test_a_missing_project_folder_is_a_message(hub: LspHub, tmp_path: Path) -> None:
    with pytest.raises(LspUnavailableError, match="does not exist"):
        hub.client(tmp_path / "nowhere")


def test_the_budget_stops_the_least_recently_used_idle_server(tmp_path: Path) -> None:
    roots = [folder(tmp_path, name) for name in ("a", "b", "c")]
    with make_hub(max_servers=2, tick_seconds=3600) as hub:
        check(hub, roots[0])
        time.sleep(0.05)
        check(hub, roots[1])
        time.sleep(0.05)
        check(hub, roots[0])  # a is newer than b now
        time.sleep(0.05)
        check(hub, roots[2])
        live = {c.root for c in hub.live()}
        assert live == {roots[0], roots[2]}, "b was used least recently"
        assert len(hub.live()) <= 2
        # the stopped one comes back on its next use, at the cost of another
        check(hub, roots[1])
        assert len(hub.live()) == 2
        assert (
            hub.client(roots[1]).crash_count == 0
        ), "a stop for the budget is no crash"


def test_a_budget_that_is_full_of_busy_servers_refuses_the_newcomer(
    tmp_path: Path,
) -> None:
    first, second = folder(tmp_path, "a"), folder(tmp_path, "b")
    with make_hub(max_servers=1, tick_seconds=3600) as hub:
        check(hub, first)
        busy = hub.client(first)
        holding, release = threading.Event(), threading.Event()

        def hold() -> None:
            with busy.session():
                holding.set()
                release.wait(10)

        thread = threading.Thread(target=hold)
        thread.start()
        assert holding.wait(5)
        answer = hub.operations(second, "types").diagnostics("a.py", "x = 1\n")
        assert not answer.ok
        assert "budget" in answer.unavailable
        assert len(hub.live()) == 1
        release.set()
        thread.join(5)
        check(hub, second)
        assert {c.root for c in hub.live()} == {second}


def test_the_idle_timer_stops_a_server_nobody_uses(tmp_path: Path) -> None:
    root = folder(tmp_path, "p")
    with make_hub(idle_seconds=0.4, tick_seconds=0.05) as hub:
        check(hub, root)
        client = hub.client(root)
        assert client.live
        assert wait_for(
            lambda: not client.live, 10
        ), "the timer thread stops it, no call is needed"
        assert "idle" in client.last_stop_reason
        assert client.crash_count == 0
        check(hub, root)
        assert client.live


def test_a_server_that_is_used_is_not_stopped_when_idle(tmp_path: Path) -> None:
    root = folder(tmp_path, "p")
    with make_hub(idle_seconds=60, tick_seconds=3600) as hub:
        check(hub, root)
        hub.tick()
        assert hub.client(root).live


def test_the_user_table_keeps_its_own_idle_time(tmp_path: Path) -> None:
    root = folder(tmp_path, "p")
    user = fake_config("ty", "types", source=lsp_config.SOURCE_USER)
    configs = {"ty": lsp_config.LspConfig(**{**user.__dict__, "idle_stop": 3600})}
    with LspHub(
        configs,
        idle_seconds=0.1,
        tick_seconds=3600,
        limits=small_limits(),
        python_for=lambda _r: "",
    ) as hub:
        check(hub, root)
        time.sleep(0.3)
        hub.tick()
        assert hub.client(
            root
        ).live, "the setting of the user wins over the hub's default"


def test_a_server_above_its_memory_limit_is_stopped(tmp_path: Path) -> None:
    root = folder(tmp_path, "p")
    with make_hub(tick_seconds=3600) as hub:
        check(hub, root)
        client = hub.client(root)
        assert client.process is not None
        client.process.rss_kb = lambda: 10 * 1024 * 1024  # type: ignore[method-assign]
        hub.tick()
        assert not client.live
        assert "memory" in client.last_stop_reason


def test_the_state_of_a_root_that_disappeared_is_dropped(tmp_path: Path) -> None:
    root = folder(tmp_path, "gone")
    with make_hub(tick_seconds=3600) as hub:
        check(hub, root)
        client = hub.client(root)
        process = client.process
        assert process is not None
        shutil.rmtree(root)
        hub.tick()
        assert not hub.clients()
        assert wait_for(lambda: not process.running)


def test_drop_stops_the_servers_of_a_project(tmp_path: Path) -> None:
    root = folder(tmp_path, "p")
    other = folder(tmp_path, "q")
    with make_hub(tick_seconds=3600) as hub:
        check(hub, root)
        check(hub, root, "lint")
        check(hub, other)
        hub.drop(root)
        assert {c.root for c in hub.clients()} == {other}
        assert len(hub.live()) == 1


def test_close_stops_everything_and_the_timer(tmp_path: Path) -> None:
    root = folder(tmp_path, "p")
    hub = make_hub(tick_seconds=0.05)
    check(hub, root)
    process = hub.client(root).process
    timer = hub._timer
    assert process is not None
    assert timer is not None
    assert timer.is_alive()
    hub.close()
    assert not process.running
    assert not timer.is_alive()
    with pytest.raises(LspUnavailableError, match="shut down"):
        hub.client(root)


def test_a_started_hub_has_one_timer_thread_for_all_servers(tmp_path: Path) -> None:
    with make_hub(tick_seconds=3600) as hub:
        for name in ("a", "b", "c"):
            check(hub, folder(tmp_path, name))
        timers = [t for t in threading.enumerate() if t.name == "lsp-hub-timer"]
        assert len(timers) == 1
        assert timers[0].daemon


def test_the_hub_announces_the_writes_of_the_tool_to_all_servers_of_the_project(
    tmp_path: Path,
) -> None:
    root = folder(tmp_path, "p")
    log = tmp_path / "log.jsonl"
    configs = {"ty": fake_config("ty", "types", FAKE_LOG=str(log))}
    with LspHub(
        configs, limits=small_limits(), python_for=lambda _r: "", tick_seconds=3600
    ) as hub:
        check(hub, root)
        (root / "a.py").write_text("x = 2\n", encoding="utf-8")
        hub.announce(root, [("a.py", 2)])
        assert wait_for(lambda: "workspace/didChangeWatchedFiles" in methods(log))


# -- git worktrees ---------------------------------------------------------------------------------------


@pytest.fixture
def worktree(tmp_path: Path) -> tuple[Path, Path]:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    main = folder(tmp_path, "main")
    git(main, "init", "-q", "-b", "main")
    git(main, "add", ".")
    git(main, "commit", "-q", "-m", "first")
    other = tmp_path / "work"
    git(main, "worktree", "add", "-q", "-b", "feature", str(other))
    return main, other.resolve()


def test_a_worktree_has_its_own_server_and_state(
    worktree: tuple[Path, Path],
) -> None:
    main, other = worktree
    with make_hub(tick_seconds=3600) as hub:
        check(hub, main)
        check(hub, other)
        first, second = hub.client(main), hub.client(other)
        assert first is not second
        assert first.root != second.root
        assert first.process is not None
        assert second.process is not None
        assert first.process is not second.process
        assert first.process.proc is not None
        assert second.process.proc is not None
        assert first.process.proc.pid != second.process.proc.pid
        assert first.process.root == main
        assert second.process.root == other
        # a change in one worktree is nobody's business in the other
        (other / "a.py").write_text("x = 99\n", encoding="utf-8")
        check(hub, other)
        check(hub, main)
        assert first.watcher is not second.watcher
        assert len(hub.live()) == 2
