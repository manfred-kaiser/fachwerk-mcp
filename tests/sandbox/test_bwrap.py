# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The bubblewrap command line, the probe and `run_sandboxed`.

The process handling (timeout, cancellation, output limit) is tested with a stand-in for `bwrap` that isolates nothing, so these tests run everywhere;
the isolation itself is tested with the real `bwrap` and skipped where it is missing or cannot start.
"""

from __future__ import annotations

import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from unittest import mock

import pytest

from fachwerk_mcp.sandbox import bwrap, config
from tests.sandbox.support import (
    TMP,
    HomeCase,
    TempCase,
    fake_state,
    needs_bwrap,
    paths_of,
    real_state,
)


def pids(marker: str, wait: float = 3.0) -> list[str]:
    """Return the processes whose command line holds `marker`, waiting up to `wait` seconds for them to be gone (a killed process takes a moment to vanish)."""
    deadline = time.monotonic() + wait
    while True:
        found = subprocess.run(  # noqa: S603
            ["pgrep", "-f", marker], capture_output=True, text=True, check=False
        ).stdout.split()
        if not found or time.monotonic() >= deadline:
            return found
        time.sleep(0.05)


class ArgumentTests(HomeCase):
    """The command line, without starting anything."""

    def test_the_arguments_give_an_own_process_space_no_network_and_an_empty_home(
        self,
    ) -> None:
        """The arguments give an own process space no network and an empty home."""
        (self.work / ".secrets.json").write_text("{}", encoding="utf-8")
        (self.work / ".state").mkdir()
        spec = bwrap.SandboxSpec(
            self.work, home=self.home, hidden=(".secrets.json", ".state", "absent")
        )
        args = bwrap.sandbox_arguments(spec)
        base = bwrap.base_arguments()
        assert "--unshare-pid" in base
        assert "--unshare-net" in base
        assert "--die-with-parent" in base
        assert base[base.index("--cap-drop") + 1] == "ALL"
        assert args[args.index("--tmpfs") : args.index("--tmpfs") + 2] == [
            "--tmpfs",
            str(self.home),
        ]
        assert str(self.work) in args
        assert args[
            args.index(str(self.work / ".secrets.json"))
            - 2 : args.index(str(self.work / ".secrets.json"))
        ] == [
            "--ro-bind",
            "/dev/null",
        ]
        assert args[args.index(str(self.work / ".state")) - 1] == "--tmpfs"
        assert str(self.work / "absent") not in args

    def test_the_whole_system_is_read_only_and_tmp_and_run_are_fresh(self) -> None:
        """The whole system is read only and tmp and run are fresh."""
        base = bwrap.base_arguments()
        assert base[base.index("--ro-bind") : base.index("--ro-bind") + 3] == [
            "--ro-bind",
            "/",
            "/",
        ]
        assert TMP in self.binds(base, "--tmpfs")
        assert "/run" in self.binds(base, "--tmpfs")
        assert "--bind" not in base

    def test_the_only_writable_place_is_the_project_folder(self) -> None:
        """The only writable place is the project folder."""
        args = bwrap.sandbox_arguments(bwrap.SandboxSpec(self.work, home=self.home))
        assert self.binds(args, "--bind") == [str(self.work)]

    def test_the_command_line_ends_with_the_command_after_the_project_folder(
        self,
    ) -> None:
        """The command line ends with the command after the project folder."""
        state = bwrap.SandboxState(available=True, program="/usr/bin/bwrap")
        command = bwrap.build_command(
            state, bwrap.SandboxSpec(self.work, home=self.home), ["ls", "-l"]
        )
        assert command[0] == "/usr/bin/bwrap"
        assert command[-5:] == ["--chdir", str(self.work), "--", "ls", "-l"]

    def test_a_hidden_name_is_not_covered_when_the_project_folder_is_too_wide(
        self,
    ) -> None:
        """A hidden name is not covered when the project folder is too wide."""
        (self.home / "x").write_text("", encoding="utf-8")
        args = bwrap.sandbox_arguments(
            bwrap.SandboxSpec(self.home, home=self.home, hidden=("x",))
        )
        assert str(self.home / "x") not in args

    def test_the_search_path_never_names_a_folder_inside_the_project_folder(
        self,
    ) -> None:
        """The search path never names a folder inside the project folder."""
        path = bwrap.command_path(self.work, f"{self.work}/bin:/usr/bin:relative:/bin")
        assert str(self.work) not in path
        assert "relative" not in path
        assert "/usr/bin" in path

    def test_the_environment_has_no_keys_or_tokens(self) -> None:
        """The environment has no keys or tokens."""
        env = bwrap.clean_environment(
            {
                "PATH": "/bin",
                "HOME": "/h",
                "API_TOKEN": "x",  # nosec B105 - a made-up value
                "AWS_SECRET_ACCESS_KEY": "y",  # nosec B105 - a made-up value
                "HTTPS_PROXY": "z",
            }
        )
        assert env["PATH"] == "/bin"
        assert env["HOME"] == "/h"
        assert env["NO_COLOR"] == "1"
        assert set(env) == {"PATH", "HOME", "PYTHONDONTWRITEBYTECODE", "NO_COLOR"}


class ProbeTests(TempCase):
    """The state of the sandbox and why it is not available."""

    def setUp(self) -> None:
        """Prepare the test."""
        super().setUp()
        self.addCleanup(bwrap.forget_probe)  # the next test probes again
        bwrap.forget_probe()

    def test_no_bwrap_means_no_sandbox_with_a_reason(self) -> None:
        """No bwrap means no sandbox with a reason."""
        with mock.patch("fachwerk_mcp.sandbox.bwrap.shutil.which", return_value=None):
            state = bwrap.probe(refresh=True)
        assert state == bwrap.SandboxState(available=False, reason=bwrap.NOT_FOUND)
        assert "not installed" in state.reason

    def test_a_bwrap_that_cannot_start_means_no_sandbox_with_a_reason(self) -> None:
        """A bwrap that cannot start means no sandbox with a reason."""
        with (
            mock.patch(
                "fachwerk_mcp.sandbox.bwrap.subprocess.run",
                side_effect=OSError("denied"),
            ),
            mock.patch(
                "fachwerk_mcp.sandbox.bwrap.shutil.which", return_value="/usr/bin/bwrap"
            ),
        ):
            state = bwrap.probe(refresh=True)
        assert (state.available, state.program, state.reason) == (
            False,
            "",
            bwrap.NOT_USABLE,
        )

    def test_a_bwrap_that_exits_with_an_error_means_no_sandbox(self) -> None:
        """A bwrap that exits with an error means no sandbox."""
        failing = subprocess.CompletedProcess(
            [], 1, b"", b"bwrap: No permissions to create new namespace"
        )
        with (
            mock.patch(
                "fachwerk_mcp.sandbox.bwrap.subprocess.run", return_value=failing
            ),
            mock.patch(
                "fachwerk_mcp.sandbox.bwrap.shutil.which", return_value="/usr/bin/bwrap"
            ),
        ):
            state = bwrap.probe(refresh=True)
        assert (state.available, state.reason) == (False, bwrap.NOT_USABLE)

    def test_a_bwrap_that_hangs_means_no_sandbox(self) -> None:
        """A bwrap that hangs means no sandbox."""
        with (
            mock.patch(
                "fachwerk_mcp.sandbox.bwrap.subprocess.run",
                side_effect=subprocess.TimeoutExpired("bwrap", 8),
            ),
            mock.patch(
                "fachwerk_mcp.sandbox.bwrap.shutil.which", return_value="/usr/bin/bwrap"
            ),
        ):
            assert not bwrap.probe(refresh=True).available

    def test_the_probe_uses_the_arguments_of_a_real_run_and_a_trivial_command(
        self,
    ) -> None:
        """The probe uses the arguments of a real run and a trivial command."""
        done = subprocess.CompletedProcess([], 0, b"", b"")
        with (
            mock.patch(
                "fachwerk_mcp.sandbox.bwrap.subprocess.run", return_value=done
            ) as run,
            mock.patch(
                "fachwerk_mcp.sandbox.bwrap.shutil.which", return_value="/usr/bin/bwrap"
            ),
        ):
            state = bwrap.probe(refresh=True)
        assert state == bwrap.SandboxState(available=True, program="/usr/bin/bwrap")
        assert run.call_args.args[0] == [
            "/usr/bin/bwrap",
            *bwrap.base_arguments(),
            "--",
            "true",
        ]

    def test_the_result_is_cached_until_a_refresh(self) -> None:
        """The result is cached until a refresh."""
        with mock.patch(
            "fachwerk_mcp.sandbox.bwrap.shutil.which", return_value=None
        ) as which:
            bwrap.probe(refresh=True)
            bwrap.probe()
            bwrap.probe()
            assert which.call_count == 1
            bwrap.probe(refresh=True)
            assert which.call_count == 2

    def test_a_switched_off_sandbox_is_not_available_and_is_not_cached(self) -> None:
        """A switched off sandbox is not available and is not cached."""
        state = bwrap.probe(enabled=False)
        assert (state.available, state.reason) == (False, bwrap.DISABLED)
        with mock.patch(
            "fachwerk_mcp.sandbox.bwrap.shutil.which", return_value=None
        ) as which:
            bwrap.probe()
            assert which.call_count == 1


class UnavailableTests(HomeCase):
    """Without a sandbox nothing runs."""

    def test_an_unavailable_sandbox_refuses_and_runs_nothing(self) -> None:
        """An unavailable sandbox refuses and runs nothing."""
        state = bwrap.SandboxState(available=False, reason="No sandbox here.")
        marker = self.work / "ran.txt"
        with pytest.raises(bwrap.SandboxUnavailableError, match="No sandbox here"):
            bwrap.run_sandboxed(state, self.spec(), ["touch", str(marker)])
        with pytest.raises(bwrap.SandboxUnavailableError, match="No sandbox here"):
            bwrap.build_command(state, self.spec(), ["touch", str(marker)])
        assert not marker.exists()

    def test_a_state_without_a_program_is_unavailable_whatever_it_claims(self) -> None:
        """A state without a program is unavailable whatever it claims."""
        state = bwrap.SandboxState(available=True, program="")
        with pytest.raises(bwrap.SandboxUnavailableError):
            bwrap.run_sandboxed(state, self.spec(), ["true"])

    def test_the_reason_is_the_one_of_the_state_or_a_default(self) -> None:
        """The reason is the one of the state or a default."""
        with pytest.raises(bwrap.SandboxUnavailableError, match="cannot be started"):
            bwrap.build_command(
                bwrap.SandboxState(available=False), self.spec(), ["true"]
            )


class RunHandlingTests(HomeCase):
    """Timeout, cancellation and output limit, with a stand-in for `bwrap`."""

    def setUp(self) -> None:
        """Prepare the test."""
        super().setUp()
        self.state = fake_state(self.base)

    def run_sh(
        self, text: str, limits: bwrap.RunLimits | None = None
    ) -> bwrap.RunResult:
        """Run sh."""
        return bwrap.run_sandboxed(
            self.state,
            self.spec(),
            ["bash", "-c", text],
            limits,
        )

    def test_a_command_returns_exit_code_and_output_of_both_streams(self) -> None:
        """A command returns exit code and output of both streams."""
        result = self.run_sh("echo out; echo err >&2; exit 3")
        assert result == bwrap.RunResult(3, "out\nerr\n")

    def test_the_command_runs_in_the_project_folder_without_a_terminal_input(
        self,
    ) -> None:
        """The command runs in the project folder without a terminal input."""
        result = self.run_sh("pwd; cat")
        assert result.output.strip() == str(self.work)

    def test_the_environment_is_the_given_one(self) -> None:
        """The environment is the given one."""
        result = bwrap.run_sandboxed(
            self.state,
            self.spec(),
            ["sh", "-c", "echo $X-$HOME"],
            env={"X": "1", "PATH": "/usr/bin:/bin"},
        )
        assert result.output.strip() == "1-"

    def test_a_timeout_kills_the_whole_process_group(self) -> None:
        """A timeout kills the whole process group."""
        marker = f"fwmcp-sleeper-{uuid.uuid4().hex}"
        started = time.monotonic()
        result = self.run_sh(
            f"(exec -a {marker} sleep 60) & echo started; wait",
            bwrap.RunLimits(timeout=0.5),
        )
        assert time.monotonic() - started < 10
        assert (result.timed_out, result.cancelled, result.exit_code) == (
            True,
            False,
            -1,
        )
        assert "started" in result.output
        assert not pids(marker), "the background process died with its group"

    def test_cancellation_kills_the_command_and_says_so(self) -> None:
        """Cancellation kills the command and says so."""
        marker = f"fwmcp-sleeper-{uuid.uuid4().hex}"
        cancel = threading.Event()
        timer = threading.Timer(0.5, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        result = self.run_sh(
            f"(exec -a {marker} sleep 60) & echo started; wait",
            bwrap.RunLimits(timeout=60, cancel=cancel),
        )
        assert time.monotonic() - started < 10
        assert (result.cancelled, result.timed_out, result.exit_code) == (
            True,
            False,
            -1,
        )
        assert not pids(marker)

    def test_an_event_that_is_already_set_runs_nothing(self) -> None:
        """An event that is already set runs nothing."""
        cancel = threading.Event()
        cancel.set()
        result = self.run_sh("touch ran.txt", bwrap.RunLimits(cancel=cancel))
        assert result.cancelled
        assert not (self.work / "ran.txt").exists()

    def test_the_output_is_limited_and_keeps_the_beginning_and_the_end(self) -> None:
        """The output is limited and keeps the beginning and the end."""
        result = self.run_sh("seq 1 200000", bwrap.RunLimits(max_output=900))
        assert result.truncated
        assert result.exit_code == 0
        assert len(result.output.encode()) <= 900 + len(bwrap.TRUNCATION_MARK)
        assert result.output.startswith("1\n2\n")
        assert result.output.endswith("200000\n")
        assert bwrap.TRUNCATION_MARK.decode() in result.output

    def test_a_short_output_is_returned_whole(self) -> None:
        """A short output is returned whole."""
        result = self.run_sh("seq 1 5", bwrap.RunLimits(max_output=900))
        assert (result.truncated, result.output) == (False, "1\n2\n3\n4\n5\n")

    def test_a_command_that_writes_without_end_is_killed_at_the_hard_cap(self) -> None:
        """A command that writes without end is killed at the hard cap."""
        with mock.patch.object(bwrap, "HARD_OUTPUT_CAP", 200_000):
            started = time.monotonic()
            result = self.run_sh("yes", bwrap.RunLimits(timeout=60, max_output=1000))
        assert time.monotonic() - started < 20
        assert (result.output_cap_hit, result.timed_out, result.exit_code) == (
            True,
            False,
            -1,
        )
        assert len(result.output) < 2000

    def test_output_that_is_not_text_does_not_break_the_answer(self) -> None:
        """Output that is not text does not break the answer."""
        result = self.run_sh("printf '\\377\\376 ok'")
        assert result.output.endswith(" ok")


@needs_bwrap
class RealSandboxTests(HomeCase):
    """The isolation, with the real bubblewrap."""

    def setUp(self) -> None:
        """Prepare the test."""
        super().setUp()
        self.state = real_state()
        (self.work / ".secrets.json").write_text(
            '{"token": "TOKEN-VALUE"}', encoding="utf-8"
        )
        (self.work / ".state").mkdir()
        (self.work / ".state" / "audit.jsonl").write_text(
            "TOKEN-VALUE", encoding="utf-8"
        )

    def run_sh(
        self,
        text: str,
        limits: bwrap.RunLimits | None = None,
        paths: config.SandboxPaths | None = None,
    ) -> bwrap.RunResult:
        """Run sh."""
        spec = bwrap.SandboxSpec(
            self.work,
            paths or config.SandboxPaths(),
            home=self.home,
            hidden=(".secrets.json", ".state"),
        )
        return bwrap.run_sandboxed(self.state, spec, ["bash", "-c", text], limits)

    def test_it_writes_in_the_project_folder_and_nowhere_else(self) -> None:
        """It writes in the project folder and nowhere else."""
        marker = f"/usr/nope-{uuid.uuid4().hex}"
        result = self.run_sh(
            f"echo x > ok.txt && echo wrote; echo y > {marker} 2>&1; echo z > /etc/nope 2>&1; echo w > {self.data}/nope 2>&1"
        )
        assert "wrote" in result.output
        assert (self.work / "ok.txt").exists()
        assert not Path(marker).exists()
        assert not Path("/etc/nope").exists()
        assert not (self.data / "nope").exists()

    def test_the_temporary_folder_is_private_and_empty(self) -> None:
        """The temporary folder is private and empty."""
        outside = Path(TMP) / f"fwmcp-visible-{uuid.uuid4().hex}"
        inside = f"{TMP}/inside.txt"
        outside.write_text("seen", encoding="utf-8")
        self.addCleanup(outside.unlink)
        result = self.run_sh(
            f"echo mine > {inside}; ls {TMP}; cat {outside} 2>/dev/null"
        )
        assert "inside.txt" in result.output
        assert outside.name not in result.output
        assert "seen" not in result.output
        assert not Path(inside).exists()

    def test_the_home_of_the_user_is_empty_and_the_hidden_files_are_hidden(
        self,
    ) -> None:
        """The home of the user is empty and the hidden files are hidden."""
        result = self.run_sh(
            f"ls -A {self.home}; cat {self.home}/.ssh/id_ed25519 2>/dev/null; cat .secrets.json 2>/dev/null; cat .state/audit.jsonl 2>/dev/null; ls -A .state | wc -l",
        )
        assert "TOKEN-VALUE" not in result.output
        assert "SECRET-KEY" not in result.output
        assert ".ssh" not in result.output
        assert result.output.strip().endswith("0"), result.output

    def test_there_is_no_network(self) -> None:
        """There is no network."""
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        port = server.getsockname()[1]
        code = f"import socket; socket.create_connection(('127.0.0.1', {port}), 2); print('CONNECTED')"
        result = self.run_sh(f'python3 -c "{code}" 2>&1; echo rc=$?')
        assert "CONNECTED" not in result.output.replace("print('CONNECTED')", "")

    def test_the_commands_do_not_see_the_processes_of_the_server(self) -> None:
        """The commands do not see the processes of the server."""
        result = self.run_sh("ls /proc | grep -c '^[0-9]'")
        assert int(result.output.split()[0]) < 20

    def test_a_background_process_does_not_outlive_its_command(self) -> None:
        """A background process does not outlive its command."""
        marker = f"fwmcp-sleeper-{uuid.uuid4().hex}"
        self.run_sh(f"(exec -a {marker} sleep 30) & echo started")
        assert not pids(marker), "the private process space ends with the call"

    def test_a_timeout_kills_everything_inside_the_sandbox(self) -> None:
        """A timeout kills everything inside the sandbox."""
        marker = f"fwmcp-sleeper-{uuid.uuid4().hex}"
        started = time.monotonic()
        result = self.run_sh(
            f"(exec -a {marker} sleep 60) & (setsid sleep 61 &) ; wait",
            bwrap.RunLimits(timeout=1),
        )
        assert time.monotonic() - started < 15
        assert result.timed_out
        for name in (marker, "sleep 61"):
            assert pids(name) == [], name

    def test_cancellation_ends_the_command(self) -> None:
        """Cancellation ends the command."""
        cancel = threading.Event()
        timer = threading.Timer(0.7, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        result = self.run_sh("sleep 60", bwrap.RunLimits(timeout=60, cancel=cancel))
        assert result.cancelled

    def test_a_program_in_its_own_environment_is_invisible_until_listed(self) -> None:
        """A program in its own environment is invisible until listed."""
        assert "tool-runs" not in self.run_sh(str(self.tool)).output
        assert (
            "tool-runs"
            in self.run_sh(
                str(self.tool), paths=paths_of(programs=["~/tools/bin/tool"])
            ).output
        )

    def test_read_only_folders_can_be_read_and_not_written_and_writable_ones_can(
        self,
    ) -> None:
        """Read only folders can be read and not written and writable ones can."""
        result = self.run_sh(
            f"cat {self.data}/a.txt; touch {self.data}/new; touch {self.other}/new",
            paths=paths_of(paths_ro=["~/data"], paths_rw=[str(self.other)]),
        )
        assert "data-content" in result.output
        assert not (self.data / "new").exists()
        assert (self.other / "new").exists()

    def test_the_project_folder_stays_writable_when_a_read_only_folder_lies_above_it(
        self,
    ) -> None:
        """The project folder stays writable when a read only folder lies above it."""
        self.run_sh("touch new.txt", paths=paths_of(paths_ro=["~/projects"]))
        assert (self.work / "new.txt").exists()

    def test_the_environment_of_a_program_is_read_only(self) -> None:
        """The environment of a program is read only."""
        self.run_sh(
            f"touch {self.tools}/new",
            paths=paths_of(programs=["~/tools/bin/tool"]),
        )
        assert not (self.tools / "new").exists()

    def test_the_system_tools_are_found(self) -> None:
        """The system tools are found."""
        assert "ok" in self.run_sh("echo ok | cat").output
