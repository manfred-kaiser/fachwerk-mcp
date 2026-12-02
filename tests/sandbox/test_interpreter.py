# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The interpreter of the project in the sandbox: what is shown for it, the refusal when it cannot be shown, `.git` read only, the real sandbox."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from fachwerk_mcp.sandbox import access, bwrap, interpreter, runner
from tests.sandbox.support import (
    HomeCase,
    fake_state,
    needs_bwrap,
    program,
    pyenv_layout,
    real_state,
    uv_layout,
)

needs_git = pytest.mark.skipif(
    shutil.which("git") is None, reason="git is not installed"
)
GIT_ENVIRONMENT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


class GrantsTests(HomeCase):
    """What is shown read only so that the interpreter starts (fake home, no sandbox needed)."""

    def test_a_virtual_environment_shows_its_base_installation(self) -> None:
        """A virtual environment shows its base installation, below the hidden home folder."""
        python = uv_layout(self.home, self.work)
        shown = interpreter.interpreter_grants(python, self.home)
        prefix = self.home / ".local/share/uv/python/cpython-3.12"
        assert not shown.problem
        assert prefix.resolve() in shown.folders
        assert self.home.resolve() not in shown.folders
        assert self.data not in shown.folders

    def test_a_plain_installation_shows_its_library_too(self) -> None:
        """A plain installation (pyenv) shows its whole prefix, not just its bin folder."""
        python = pyenv_layout(self.home)
        prefix = Path(python).parent.parent
        shown = interpreter.interpreter_grants(python, self.home)
        assert not shown.problem
        assert prefix in shown.folders

    def test_a_folder_without_a_library_is_no_installation(self) -> None:
        """A loose `bin/python` without a library folder shows its bin folder only, not the folder above."""
        python = pyenv_layout(self.home, library=False)
        shown = interpreter.interpreter_grants(python, self.home)
        assert shown.folders == (Path(python).parent,)

    def test_the_home_folder_and_secret_places_are_never_shown(self) -> None:
        """The prefix is never the home folder or a folder that holds a protected place."""
        (self.home / "lib").mkdir()
        python = str(program(self.home / "bin" / "python", "#!/bin/sh\n"))
        shown = interpreter.interpreter_grants(python, self.home)
        assert shown.folders == (self.home / "bin",)
        assert not shown.problem
        installed = pyenv_layout(self.home)
        prefix = Path(installed).parent.parent
        guarded = interpreter.interpreter_grants(
            installed, self.home, (prefix / "lib" / "python3.12",)
        )
        assert prefix not in guarded.folders

    def test_an_interpreter_in_a_secret_place_cannot_be_shown_and_says_why(
        self,
    ) -> None:
        """An interpreter inside a secret place gives a problem and no folder."""
        python = str(program(self.home / ".ssh" / "bin" / "python", "#!/bin/sh\n"))
        shown = interpreter.interpreter_grants(python, self.home)
        assert not shown.folders
        assert "cannot be shared" in shown.problem

    def test_nothing_is_shown_for_the_system_or_for_a_bare_name(self) -> None:
        """The interpreter of the system and a bare name need nothing."""
        for python in ("/bin/sh", "python3", ""):
            shown = interpreter.interpreter_grants(python, self.home)
            assert (shown.folders, shown.problem) == ((), "")

    def test_a_missing_interpreter_is_a_problem(self) -> None:
        """An interpreter that is gone is a problem with a sentence, not a crash."""
        shown = interpreter.interpreter_grants(
            str(self.home / "gone" / "python"), self.home
        )
        assert "does not exist" in shown.problem


class EnvironmentTests(HomeCase):
    """The `PATH` of a command."""

    def test_the_virtual_environment_comes_first(self) -> None:
        """The bin folder of a virtual environment comes first and `VIRTUAL_ENV` is set."""
        python = uv_layout(self.home, self.work)
        env = interpreter.command_environment(python, {"PATH": "/usr/bin:/bin"})
        assert env["PATH"] == f"{Path(python).parent}:/usr/bin:/bin"
        assert env["VIRTUAL_ENV"] == str(self.work / ".venv")

    def test_a_plain_installation_comes_first_too(self) -> None:
        """The folder of a plain interpreter comes first, so `python` is the project's."""
        python = pyenv_layout(self.home)
        env = interpreter.command_environment(python, {"PATH": "/usr/bin"})
        assert env["PATH"] == f"{Path(python).parent}:/usr/bin"
        assert "VIRTUAL_ENV" not in env

    def test_a_folder_on_the_path_already_stays_where_it_is(self) -> None:
        """The system interpreter does not change the order of the system folders."""
        env = interpreter.command_environment(
            "/usr/bin/python3", {"PATH": "/usr/local/bin:/usr/bin"}
        )
        assert env["PATH"] == "/usr/local/bin:/usr/bin"

    def test_a_bare_name_does_not_look_at_the_current_folder(self) -> None:
        """A bare name looks at nothing (no `activate` of the current folder is read)."""
        (self.base / "activate").write_text("", encoding="utf-8")
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.base)
        env = interpreter.command_environment("python3", {"PATH": "/usr/bin"})
        assert env["PATH"] == "/usr/bin"
        assert "VIRTUAL_ENV" not in env


class GateTests(HomeCase):
    """The question about paths outside knows the interpreter and the `PATH` of the command."""

    def gate(
        self, python: str, environ: dict[str, str] | None = None
    ) -> access.OutsideGate:
        """Return a gate for the project that asks nothing (every question is refused)."""
        return access.OutsideGate(self.spec(), None, python=python, environ=environ)

    def test_the_gate_looks_on_the_path_of_the_command_not_on_the_one_of_the_server(
        self,
    ) -> None:
        """`python` is found in the virtual environment of the project and needs no question."""
        python = uv_layout(self.home, self.work)
        gate = self.gate(python, {"PATH": "/usr/bin:/bin"})
        assert gate.search_path is not None
        assert gate.search_path.startswith(str(Path(python).parent))
        assert gate.check("python --version") == ("", [])

    def test_a_program_that_only_the_command_path_names_is_asked_about(self) -> None:
        """A program below the hidden home folder that is on the `PATH` of the command is found by its bare name."""
        asked: list[str] = []

        def ask(outside: access.Outside, _command: str) -> str:
            asked.append(outside.shown)
            return "once"

        gate = access.OutsideGate(
            self.spec(),
            ask,
            environ={"PATH": f"{self.tools / 'bin'}:/usr/bin"},
        )
        _, granted = gate.check("tool")
        assert asked == ["tool"]
        assert self.tools in granted

    def test_an_interpreter_that_cannot_be_shown_is_refused_before_a_question(
        self,
    ) -> None:
        """An interpreter in a secret place is refused with the reason, nobody is asked."""
        python = str(program(self.home / ".ssh" / "bin" / "python", "#!/bin/sh\n"))
        text, granted = self.gate(python, {"PATH": "/usr/bin"}).check(
            "python --version"
        )
        assert "not possible" in text
        assert not granted


class RefusalTests(HomeCase):
    """A program the sandbox cannot show is never replaced by another one; a failure names the interpreter."""

    def run_in(self, python: str, command: str) -> str:
        """Run a command with the stand-in of `bwrap` (nothing is isolated; the refusal comes before)."""
        return runner.run_project_command(
            fake_state(self.base),
            self.spec(),
            python,
            command,
            environ={"PATH": "/usr/bin:/bin"},
        )

    def secret_python(self) -> str:
        """Return an interpreter that lies in a secret place."""
        return str(
            program(self.home / ".ssh" / "bin" / "python", "#!/bin/sh\necho RAN\n")
        )

    def test_python_is_refused_when_the_interpreter_of_the_project_cannot_be_shown(
        self,
    ) -> None:
        """`python` does not silently become the `python` of the host."""
        python = self.secret_python()
        with pytest.raises(runner.CommandError) as refused:
            self.run_in(python, "python --version")
        text = str(refused.value)
        assert (
            f"The interpreter of the project ({python}) cannot be shown in the sandbox"
            in text
        )
        assert "cannot be shared" in text
        assert "The command was not run" in text
        assert "another Python of the system" in text

    def test_the_interpreter_by_its_path_is_refused_with_the_reason(self) -> None:
        """The path of an interpreter in a secret place is refused too."""
        python = self.secret_python()
        with pytest.raises(runner.CommandError, match="cannot be shown in the sandbox"):
            self.run_in(python, f"{python} --version")

    def test_a_missing_interpreter_is_refused_not_replaced(self) -> None:
        """An interpreter that was removed does not turn `python3` into the system one."""
        with pytest.raises(runner.CommandError, match="does not exist"):
            self.run_in(str(self.home / "gone" / "bin" / "python"), "python3 -V")

    def test_a_program_outside_that_nobody_allowed_is_refused(self) -> None:
        """A program below the hidden home folder without a grant is refused by name."""
        with pytest.raises(runner.CommandError, match="not visible in the sandbox"):
            self.run_in("python3", str(self.tool))

    def test_a_failing_command_names_the_interpreter_that_cannot_be_shown(self) -> None:
        """A command that does not use `python` runs; when it fails the answer says which interpreter and why."""
        python = self.secret_python()
        failed = self.run_in(python, "false")
        assert failed.startswith("Finished with code 1.")
        assert (
            f"Note: The interpreter of the project ({python}) cannot be shown in the sandbox."
            in failed
        )
        assert "cannot be shared" in failed
        assert "Note: The interpreter" not in self.run_in(python, "true")

    def test_a_shown_interpreter_leaves_the_answer_plain(self) -> None:
        """A failing command with a visible interpreter gets no note about it."""
        python = uv_layout(self.home, self.work)
        failed = self.run_in(python, "false")
        assert "interpreter" not in failed


@needs_bwrap
class RealInterpreterTests(HomeCase):
    """The real sandbox: the interpreter of the project is the one that runs."""

    def run_in(self, python: str, command: str, **extra: object) -> str:
        """Run a command in bubblewrap with a fake home folder."""
        spec = self.spec(extra.pop("paths", None))  # type: ignore[arg-type]  # a `SandboxPaths` or nothing
        return runner.run_project_command(real_state(), spec, python, command)

    def test_the_python_of_a_uv_style_environment_is_the_python_that_runs(self) -> None:
        """The link of the virtual environment points below the hidden home; `python --version` still runs the project's interpreter."""
        python = uv_layout(self.home, self.work)
        assert (
            self.run_in(python, "python --version")
            == "Finished with code 0.\nFAKE-INTERPRETER --version\n"
        )
        assert (
            self.run_in(python, f"{python} -V")
            == "Finished with code 0.\nFAKE-INTERPRETER -V\n"
        )

    def test_a_plain_installation_below_the_home_folder_has_its_library(self) -> None:
        """A pyenv-style interpreter runs and sees its `lib` folder; the rest of the home folder stays hidden."""
        python = pyenv_layout(self.home)
        assert (
            self.run_in(python, "python --version")
            == "Finished with code 0.\nPLAIN-INTERPRETER python3.12\n"
        )
        listing = self.run_in(python, f"ls -A {self.home}")
        assert ".pyenv" in listing
        assert ".ssh" not in listing
        assert "data" not in listing

    def test_the_installation_is_read_only(self) -> None:
        """The command cannot change the interpreter it runs on."""
        python = pyenv_layout(self.home)
        prefix = Path(python).parent.parent
        failed = self.run_in(python, f"touch {prefix}/lib/planted.py")
        assert failed.startswith("Finished with code 1.")
        assert not (prefix / "lib" / "planted.py").exists()

    def test_an_interpreter_in_a_secret_place_is_never_replaced_by_the_one_of_the_host(
        self,
    ) -> None:
        """Nothing runs when the interpreter of the project cannot be shown, whatever `python` the host has."""
        python = str(
            program(self.home / ".ssh" / "bin" / "python", "#!/bin/sh\necho RAN\n")
        )
        with pytest.raises(runner.CommandError, match="cannot be shown"):
            self.run_in(python, "python --version")

    def test_the_sandbox_has_no_network_and_writes_only_in_the_project(self) -> None:
        """No network interface but `lo`; a write lands in the project only."""
        python = uv_layout(self.home, self.work)
        names = {
            line.split(":")[0].strip()
            for line in self.run_in(python, "cat /proc/net/dev").splitlines()
            if ":" in line
        }
        assert names <= {"lo"}
        assert self.run_in(python, "touch made.txt").startswith("Finished with code 0.")
        assert (self.work / "made.txt").is_file()
        for outside in (
            self.data / "new.txt",
            self.home / "new.txt",
            Path("/usr/new.txt"),
        ):
            self.run_in(python, f"touch {outside}")
            assert not outside.exists()


@needs_bwrap
class RealGitTests(HomeCase):
    """`.git` of the project is read only inside the sandbox."""

    def setUp(self) -> None:
        """Give the project a `.git` folder with hooks and a configuration."""
        super().setUp()
        (self.work / ".git" / "hooks").mkdir(parents=True)
        (self.work / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    def run_in(self, command: str, *, protect_git: bool = True) -> str:
        """Run a command in bubblewrap."""
        spec = bwrap.SandboxSpec(self.work, home=self.home, protect_git=protect_git)
        return runner.run_project_command(real_state(), spec, "python3", command)

    def test_hooks_and_configuration_cannot_be_planted(self) -> None:
        """A command can neither add a hook nor change or remove the configuration."""
        for command in (
            "touch .git/hooks/pre-commit",
            "touch .git/config",
            "rm .git/config",
            "mkdir .git/refs",
        ):
            assert self.run_in(command).startswith("Finished with code 1."), command
        assert not (self.work / ".git" / "hooks" / "pre-commit").exists()
        assert (self.work / ".git" / "config").read_text(encoding="utf-8") == "[core]\n"
        assert not (self.work / ".git" / "refs").exists()

    def test_the_rest_of_the_project_stays_writable(self) -> None:
        """Files next to `.git` and files with a similar name can be written."""
        for name in (
            "made.txt",
            ".gitignore",
            ".github/workflow.yml",
            ".pytest_cache/x",
            ".mypy_cache/x",
        ):
            self.run_in(f"mkdir -p {Path(name).parent}")
            assert self.run_in(f"touch {name}").startswith(
                "Finished with code 0."
            ), name
            assert (self.work / name).is_file()

    def test_the_switch_in_the_configuration_makes_it_writable(self) -> None:
        """With `protect_git` off the folder is writable like the rest of the project."""
        assert self.run_in("touch .git/hooks/pre-commit", protect_git=False).startswith(
            "Finished with code 0."
        )
        assert (self.work / ".git" / "hooks" / "pre-commit").is_file()

    def test_a_failing_write_says_why_it_failed(self) -> None:
        """The answer of a failed command that tried to write in `.git` explains the read-only folder."""
        text = self.run_in("touch .git/hooks/pre-commit")
        assert "it is read only inside the sandbox" in text
        assert "protect_git = false" in text
        assert "read only inside the sandbox" not in self.run_in("ls missing-file")
        assert "read only inside the sandbox" not in self.run_in(
            "touch .git/hooks/x", protect_git=False
        )

    @needs_git
    def test_git_reads_but_a_git_write_is_explained(self) -> None:
        """`git status` works in the sandbox; `git config` fails with the explanation."""
        subprocess.run(  # noqa: S603  # nosec B603 - git with fixed arguments in a temporary folder
            [
                "git",
                "init",
                "-q",
                str(self.work),
            ],  # nosec B607 - the tool under test
            check=True,
            env={**os.environ, **GIT_ENVIRONMENT},
        )
        status = self.run_in("git status --short")
        assert status.startswith("Finished with code 0.")
        failed = self.run_in("git config user.name Planted")
        assert failed.startswith("Finished with code")
        assert "read only inside the sandbox" in failed
        assert "Planted" not in (self.work / ".git" / "config").read_text(
            encoding="utf-8"
        )


class GitArgumentsTests(HomeCase):
    """The mount arguments, without running anything."""

    def test_git_is_bound_read_only_after_the_project(self) -> None:
        """`.git` follows the writable project mount, so it is read only on top of it."""
        (self.work / ".git").mkdir()
        args = bwrap.sandbox_arguments(self.spec())
        project = args.index(str(self.work))
        git = str(self.work / ".git")
        assert args[args.index(git) - 1] == "--ro-bind"
        assert args.index(git) > project
        assert args[project - 1] == "--bind"

    def test_no_git_folder_no_mount_and_a_switch(self) -> None:
        """No `.git` means no mount; the switch turns it off; a link is left alone."""
        assert str(self.work / ".git") not in bwrap.sandbox_arguments(self.spec())
        (self.work / ".git").mkdir()
        off = bwrap.SandboxSpec(self.work, home=self.home, protect_git=False)
        assert str(self.work / ".git") not in bwrap.sandbox_arguments(off)
        (self.work / ".git").rmdir()
        (self.work / ".git").symlink_to(self.other)
        assert str(self.work / ".git") not in bwrap.sandbox_arguments(self.spec())

    def test_a_worktree_file_is_bound_too(self) -> None:
        """The `.git` file of a worktree is read only as well."""
        (self.work / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
        assert self.binds(bwrap.sandbox_arguments(self.spec()), "--ro-bind") == [
            str(self.work / ".git")
        ]
