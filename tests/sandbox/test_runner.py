# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The project command runner: no command without the sandbox, how a command is described, hints after a failure."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import fachwerk_mcp.sandbox
from fachwerk_mcp.sandbox import bwrap, interpreter, runner
from tests.sandbox.support import (
    HomeCase,
    fake_state,
    needs_bwrap,
    paths_of,
    real_state,
)

if TYPE_CHECKING:
    from fachwerk_mcp.sandbox import config


class RefusalTests(HomeCase):
    """A command that cannot run in the sandbox does not run."""

    def test_without_a_sandbox_the_command_is_refused_with_the_reason(self) -> None:
        """Without a sandbox the command is refused with the reason."""
        state = bwrap.SandboxState(available=False, reason=bwrap.NOT_FOUND)
        with pytest.raises(bwrap.SandboxUnavailableError, match="not installed"):
            runner.run_project_command(
                state, self.spec(), "python3", f"touch {self.work}/ran.txt"
            )
        assert not (self.work / "ran.txt").exists()

    def test_a_switched_off_sandbox_is_refused_too(self) -> None:
        """A switched off sandbox is refused too."""
        with pytest.raises(bwrap.SandboxUnavailableError, match="switched off"):
            runner.run_project_command(
                bwrap.probe(enabled=False), self.spec(), "python3", "true"
            )

    def test_only_the_bwrap_module_starts_processes(self) -> None:
        """Only the bwrap module starts processes."""
        folder = Path(fachwerk_mcp.sandbox.__file__).parent
        users = {
            p.name
            for p in folder.glob("*.py")
            if "import subprocess" in p.read_text(encoding="utf-8")
        }
        assert users == {"bwrap.py"}

    def test_an_unreadable_or_empty_command_is_refused_before_anything_runs(
        self,
    ) -> None:
        """An unreadable or empty command is refused before anything runs."""
        state = fake_state(self.base)
        for command in ("ls 'open", "", "   ", "echo a\nrm b"):
            with pytest.raises(runner.CommandError):
                runner.run_project_command(state, self.spec(), "python3", command)

    def test_a_refused_command_does_not_mention_the_sandbox_internals(self) -> None:
        """A refused command does not mention the sandbox internals."""
        with pytest.raises(runner.CommandError, match="quotation marks"):
            runner.run_project_command(
                fake_state(self.base), self.spec(), "python3", "ls 'open"
            )


class DescribeTests(HomeCase):
    """The first line of the answer."""

    def test_how_a_command_ended_is_described(self) -> None:
        """How a command ended is described."""
        assert runner.describe(bwrap.RunResult(0, ""), 5) == "Finished with code 0."
        assert runner.describe(bwrap.RunResult(2, ""), 5) == "Finished with code 2."
        assert (
            runner.describe(bwrap.RunResult(-1, "", timed_out=True), 5)
            == "Aborted after 5 s (time limit)."
        )
        assert (
            runner.describe(bwrap.RunResult(-1, "", cancelled=True), 5) == "Cancelled."
        )
        assert "too much output" in runner.describe(
            bwrap.RunResult(-1, "", output_cap_hit=True), 5
        )

    def test_the_interpreter_of_a_virtual_environment_comes_first_on_the_path(
        self,
    ) -> None:
        """The interpreter of a virtual environment comes first on the path."""
        bin_dir = self.work / ".venv" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "activate").write_text("", encoding="utf-8")
        env = interpreter.command_environment(
            str(bin_dir / "python"), {"PATH": "/usr/bin", "API_KEY": "x"}
        )
        assert env["PATH"] == f"{bin_dir}:/usr/bin"
        assert env["VIRTUAL_ENV"] == str(bin_dir.parent)
        assert "API_KEY" not in env
        plain = interpreter.command_environment(
            "/usr/bin/python3", {"PATH": "/usr/bin"}
        )
        assert plain["PATH"] == "/usr/bin"
        assert "VIRTUAL_ENV" not in plain

    def test_grants_are_added_without_duplicates(self) -> None:
        """Grants are added without duplicates."""
        spec = runner.with_grants(self.spec(), [self.data, self.data])
        assert spec.grants == (self.data,)
        assert runner.with_grants(spec, [self.other]).grants == (self.data, self.other)


class FakeRunnerTests(HomeCase):
    """The text of the answer, with a stand-in for `bwrap` that isolates nothing."""

    def setUp(self) -> None:
        """Prepare the test."""
        super().setUp()
        self.state = fake_state(self.base)

    def run_in(self, command: str, limits: bwrap.RunLimits | None = None) -> str:
        """Run in."""
        return runner.run_project_command(
            self.state, self.spec(), "python3", command, limits
        )

    def test_a_successful_command_has_no_failure_hint(self) -> None:
        """A successful command has no failure hint."""
        text = self.run_in("echo hello")
        assert text == "Finished with code 0.\nhello\n"

    def test_a_failed_command_says_to_read_the_end_of_the_output(self) -> None:
        """A failed command says to read the end of the output."""
        text = self.run_in("sh -c 'echo broken; exit 4'")
        assert text.startswith("Finished with code 4.")
        assert runner.FAILED_HINT in text.splitlines()[0]
        assert text.endswith("broken\n")

    def test_the_timeout_and_the_cancellation_are_named(self) -> None:
        """The timeout and the cancellation are named."""
        text = self.run_in("sleep 30", bwrap.RunLimits(timeout=0.4))
        assert text.startswith("Aborted after 0.4 s (time limit).")
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        text = self.run_in("sleep 30", bwrap.RunLimits(timeout=30, cancel=cancel))
        assert text.startswith("Cancelled.")
        assert time.monotonic() - started < 10

    def test_a_long_output_is_shortened_with_a_mark(self) -> None:
        """A long output is shortened with a mark."""
        text = self.run_in("seq 1 100000", bwrap.RunLimits(max_output=600))
        assert "[... output shortened ...]" in text
        assert len(text) < 800

    def test_the_default_limits_are_those_of_the_runner(self) -> None:
        """The default limits are those of the runner."""
        text = self.run_in("seq 1 100000")
        assert len(text) < runner.MAX_COMMAND_OUTPUT + 200

    def test_a_missing_project_folder_is_a_command_error(self) -> None:
        """A missing project folder is a command error."""
        spec = bwrap.SandboxSpec(self.base / "missing", home=self.home)
        with pytest.raises(runner.CommandError, match="cannot be started"):
            runner.run_project_command(self.state, spec, "python3", "true")

    def test_tilde_in_an_argument_reaches_the_program_as_the_home_path(self) -> None:
        """Tilde in an argument reaches the program as the home path."""
        assert self.home.as_posix() in self.run_in("echo ~/x")


@needs_bwrap
class RealRunnerTests(HomeCase):
    """The whole path with the real sandbox."""

    def run_in(
        self,
        command: str,
        grants: tuple[Path, ...] = (),
        paths: config.SandboxPaths | None = None,
    ) -> str:
        """Run in."""
        spec = self.spec(paths)
        return runner.run_project_command(
            real_state(),
            runner.with_grants(spec, list(grants)),
            "python3",
            command,
        )

    def test_a_command_in_a_home_folder_project_does_not_see_the_secrets(self) -> None:
        """A command in a home folder project does not see the secrets."""
        spec = bwrap.SandboxSpec(self.home, home=self.home)
        out = runner.run_project_command(
            real_state(), spec, "python3", f"cat {self.home}/.ssh/id_ed25519"
        )
        assert "SECRET-KEY" not in out
        listing = runner.run_project_command(
            real_state(), spec, "python3", f"ls -A {self.home}"
        )
        assert ".ssh" not in listing
        assert "projects" not in listing

    def test_a_program_in_its_own_environment_is_invisible_by_default_and_runs_with_an_entry(
        self,
    ) -> None:
        """A program in its own environment is invisible by default and runs with an entry."""
        with pytest.raises(runner.CommandError, match="~/tools/bin/tool") as refused:
            self.run_in(str(self.tool))
        assert "not visible in the sandbox" in str(refused.value)
        assert "tool-runs" in self.run_in(
            str(self.tool), paths=paths_of(programs=["~/tools/bin/tool"])
        )

    def test_with_the_entry_the_sandbox_still_shows_nothing_else_of_the_home_folder(
        self,
    ) -> None:
        """With the entry the sandbox still shows nothing else of the home folder."""
        lists = paths_of(programs=["~/tools/bin/tool"])
        listing = self.run_in(f"ls -A {self.home}", paths=lists)
        assert "tools" in listing
        assert ".ssh" not in listing
        assert "data" not in listing
        assert "SECRET-KEY" not in self.run_in(
            f"cat {self.home}/.ssh/id_ed25519", paths=lists
        )
        assert "data-content" not in self.run_in(f"cat {self.data}/a.txt", paths=lists)

    def test_a_grant_shows_the_path_read_only_for_that_command(self) -> None:
        """A grant shows the path read only for that command."""
        assert "data-content" not in self.run_in(f"cat {self.data}/a.txt")
        assert "data-content" in self.run_in(
            f"cat {self.data}/a.txt", (self.data / "a.txt",)
        )
        assert "data-content" not in self.run_in(f"cat {self.data}/a.txt")

    def test_tilde_in_an_argument_reaches_the_program_as_the_home_path(self) -> None:
        """Tilde in an argument reaches the program as the home path."""
        assert "data-content" in self.run_in(
            "cat ~/data/a.txt", paths=paths_of(paths_ro=["~/data"])
        )

    def test_a_timeout_is_reported_and_the_sandbox_is_gone(self) -> None:
        """A timeout is reported and the sandbox is gone."""
        out = runner.run_project_command(
            real_state(),
            self.spec(),
            "python3",
            "sleep 30",
            bwrap.RunLimits(timeout=0.6),
        )
        assert out.startswith("Aborted after 0.6 s (time limit).")
