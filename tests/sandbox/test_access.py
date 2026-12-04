# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Paths of a command outside the sandbox: finding them, the refusal, the grants, the hint after a failure."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.sandbox import access, bwrap, config
from tests.sandbox.support import HomeCase

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path


class AccessTests(HomeCase):
    """What `inspect` finds."""

    def inspect(
        self,
        command: str,
        paths: config.SandboxPaths | None = None,
        grants: Sequence[Path] = (),
    ) -> list[access.Outside]:
        """Inspect."""
        return access.inspect(
            command,
            self.work,
            paths or config.SandboxPaths(),
            grants,
            home=self.home,
            search_path="/usr/bin:/bin",
        )

    def test_a_program_and_its_path_arguments_outside_are_found(self) -> None:
        """A program and its path arguments outside are found."""
        found = self.inspect(
            f"{self.tool} --in {self.data}/a.txt --out=~/data/b ~/data/a.txt"
        )
        assert [(f.role, f.path) for f in found] == [
            ("program", self.tool),
            ("path", self.data / "a.txt"),
        ]
        assert found[0].folders == (self.tools,)

    def test_what_the_sandbox_shows_is_not_asked_about(self) -> None:
        """What the sandbox shows is not asked about."""
        assert not (
            self.inspect(
                f"cat {self.work}/readme.txt readme.txt /usr/bin/env /etc/hostname"
            )
        )
        assert not (
            self.inspect(
                f"cat {self.data}/a.txt", config.SandboxPaths(paths_ro=["~/data"])
            )
        )
        assert not (
            self.inspect(
                f"{self.tool}", config.SandboxPaths(programs=["~/tools/bin/tool"])
            )
        )
        assert not self.inspect(f"cat {self.data}/a.txt", grants=[self.data])

    def test_secret_places_and_the_home_folder_are_refused_without_a_question(
        self,
    ) -> None:
        """Secret places and the home folder are refused without a question."""
        for argument in (f"{self.home}/.ssh/id_ed25519", "~/.ssh", str(self.home), "~"):
            found = self.inspect(f"cat {argument}")
            assert len(found) == 1, argument
            assert found[0].refused, argument

    def test_a_protected_place_is_refused_without_a_question(self) -> None:
        """A protected place is refused without a question."""
        mine = self.home / "server-state"
        mine.mkdir()
        found = access.inspect(
            f"cat {mine}",
            self.work,
            config.SandboxPaths(),
            home=self.home,
            search_path="/usr/bin:/bin",
            protected=(mine,),
        )
        assert len(found) == 1
        assert found[0].refused

    def test_a_path_that_does_not_exist_is_not_asked_about(self) -> None:
        """A path that does not exist is not asked about."""
        assert not self.inspect("touch ~/new.txt")

    def test_a_malformed_command_line_names_nothing(self) -> None:
        """A malformed command line names nothing."""
        assert not self.inspect("ls 'open")
        assert not self.inspect("")

    def test_tilde_is_expanded_only_for_whole_tokens(self) -> None:
        """Tilde is expanded only for whole tokens."""
        assert access.expand_tilde(["cat", "~/x", "--in=~/y", "a~/b"], self.home) == [
            "cat",
            f"{self.home}/x",
            f"--in={self.home}/y",
            "a~/b",
        ]


class GateTests(HomeCase):
    """The check before a command: what outside the sandbox is refused."""

    def gate(
        self, paths: Callable[[], config.SandboxPaths] = config.SandboxPaths
    ) -> access.OutsideGate:
        """Gate."""
        return access.OutsideGate(
            bwrap.SandboxSpec(self.work, home=self.home),
            paths,
            environ={"PATH": "/usr/bin:/bin"},
        )

    def test_a_path_outside_means_the_command_does_not_run_and_the_text_names_the_configuration(
        self,
    ) -> None:
        """A path outside means the command does not run and the text names the configuration."""
        text = self.gate().check(f"cat {self.data}/a.txt")
        assert "outside the sandbox" in text
        assert "configuration" in text

    def test_the_stored_lists_are_read_at_each_call(self) -> None:
        """The stored lists are read at each call."""
        stored = config.SandboxPaths()
        gate = self.gate(lambda: stored)
        assert gate.check(f"cat {self.data}/a.txt")
        stored.paths_ro.append("~/data")
        assert gate.check(f"cat {self.data}/a.txt") == ""

    def test_secret_places_are_refused_and_the_command_does_not_run(self) -> None:
        """Secret places are refused and the command does not run."""
        text = self.gate().check(f"cat {self.home}/.ssh/id_ed25519")
        assert "not possible" in text

    def test_a_grant_never_gives_write_access(self) -> None:
        """A grant is shown read only."""
        spec = bwrap.SandboxSpec(self.work, home=self.home, grants=(self.data,))
        assert not self.binds(bwrap.sandbox_arguments(spec), "--bind")[:-1]

    def test_a_secret_folder_cannot_be_smuggled_in_as_a_grant(self) -> None:
        """A secret folder cannot be smuggled in as a grant."""
        spec = bwrap.SandboxSpec(
            self.work, home=self.home, grants=(self.home / ".ssh", self.home)
        )
        args = bwrap.sandbox_arguments(spec)
        assert str(self.home / ".ssh") not in args
        assert self.binds(args, "--bind") == [str(self.work)]

    def test_the_environment_of_a_program_that_cannot_be_shown_is_refused(self) -> None:
        # a program directly in the home folder would need the whole home folder
        """The environment of a program that cannot be shown is refused."""
        home_tool = self.home / "direct"
        home_tool.write_text("#!/bin/sh\n", encoding="utf-8")
        home_tool.chmod(0o755)
        assert "not possible" in self.gate().check(str(home_tool))

    def test_the_hint_after_a_failed_command_names_the_path_outside(self) -> None:
        """The hint after a failed command names the path outside."""
        empty = config.SandboxPaths()
        hint = access.outside_hint(
            f"cat: {self.data}/a.txt: No such file or directory",
            self.work,
            empty,
            home=self.home,
        )
        assert "~/data/a.txt" in hint
        assert "configuration" in hint
        assert (
            access.outside_hint(
                f"cat: {self.home}/.ssh/id_ed25519: x", self.work, empty, home=self.home
            )
            == ""
        )
        assert (
            access.outside_hint("cat: /etc/hostname", self.work, empty, home=self.home)
            == ""
        )
