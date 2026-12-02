# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The `[sandbox]` configuration: reading it from a file or a mapping, checking entries, the mounts that follow from it."""

from __future__ import annotations

import shutil
from pathlib import Path

from fachwerk_mcp.sandbox import bwrap, config
from tests.sandbox.support import HomeCase, paths_of


class ConfigTests(HomeCase):
    """Defaults, entries and the arguments built from them."""

    def refused(self, kind: str, raw: str, protected: tuple[Path, ...] = ()) -> str:
        """Refused."""
        real, problem = config.check_entry(raw, kind, self.home, protected)
        assert real is None, raw
        assert problem, raw
        return problem

    def test_the_default_is_empty_and_the_sandbox_sees_the_project_folder_only(
        self,
    ) -> None:
        """The default is empty and the sandbox sees the project folder only."""
        stored, problems = config.load(None)
        assert (stored.paths_ro, stored.paths_rw, stored.programs, stored.stored) == (
            [],
            [],
            [],
            False,
        )
        assert not problems
        args = bwrap.sandbox_arguments(self.spec())
        assert self.binds(args, "--bind") == [str(self.work)]
        assert self.binds(args, "--tmpfs") == [str(self.home)]
        assert str(self.tools) not in args
        assert str(self.data) not in args

    def test_extra_folders_and_programs_become_the_expected_mounts(self) -> None:
        """Extra folders and programs become the expected mounts."""
        args = bwrap.sandbox_arguments(
            self.spec(
                paths_of(
                    paths_ro=["~/data"],
                    paths_rw=[str(self.other)],
                    programs=["~/tools/bin/tool"],
                ),
            ),
        )
        ro = self.binds(args, "--ro-bind")
        assert str(self.data) in ro
        # the environment of the program (pyvenv.cfg one level up), not only its folder
        assert str(self.tools) in ro
        assert str(self.tools / "bin") not in ro
        assert set(self.binds(args, "--bind")) == {str(self.other), str(self.work)}
        # the project folder is mounted last, so nothing above it makes it read only
        assert self.binds(args, "--bind")[-1] == str(self.work)

    def test_a_program_without_an_environment_shows_only_its_folder(self) -> None:
        """A program without an environment shows only its folder."""
        plain = self.home / "bin"
        plain.mkdir()
        (plain / "x").write_text("#!/bin/sh\n", encoding="utf-8")
        (plain / "x").chmod(0o755)
        args = bwrap.sandbox_arguments(self.spec(paths_of(programs=["~/bin/x"])))
        assert str(plain) in self.binds(args, "--ro-bind")

    def test_dangerous_and_wrong_entries_are_refused(self) -> None:
        """Dangerous and wrong entries are refused."""
        (self.home / "link").symlink_to(self.data)
        for raw in (
            "/",
            "~",
            "~/",
            str(self.home),
            str(self.home.parent),
            "~/.ssh",
            "~/.ssh/id_ed25519",
        ):
            self.refused("ro", raw)
        (self.home / ".gnupg").mkdir()
        self.refused("ro", "~/.gnupg")
        self.refused("ro", "relative/path")
        self.refused("ro", "data")
        self.refused("ro", "~/data/../.ssh")
        self.refused("ro", "~/does-not-exist")
        self.refused("ro", "~/link")  # a link as the last part
        self.refused("ro", "")
        self.refused("ro", "~/data\n")
        self.refused("ro", "x" * 400)
        self.refused("rw", "~/data/a.txt")  # writable only for folders
        self.refused("program", "~/data")  # a folder is no program
        self.refused("program", "~/data/a.txt")  # not executable

    def test_the_places_of_the_server_can_never_be_shared(self) -> None:
        """The places of the server can never be shared."""
        state = self.home / ".local" / "state" / "fachwerk-mcp"
        state.mkdir(parents=True)
        self.refused("ro", "~/.local/state/fachwerk-mcp")
        elsewhere = self.base / "outer" / "custom-state"
        elsewhere.mkdir(parents=True)
        assert "cannot be shared" in self.refused("ro", str(elsewhere), (elsewhere,))
        # a folder that merely contains such a place is refused as well
        assert "contains a place" in self.refused(
            "ro", str(elsewhere.parent), (elsewhere,)
        )

    def test_a_folder_that_holds_a_secret_place_is_refused_too(self) -> None:
        """A folder that holds a secret place is refused too."""
        (self.home / ".config" / "gh").mkdir(parents=True)
        assert "contains a place with credentials" in self.refused("ro", "~/.config")

    def test_a_link_that_leaves_the_home_folder_is_refused_in_the_middle(self) -> None:
        """A link that leaves the home folder is refused in the middle."""
        outside = self.base / "outside"
        outside.mkdir()
        (self.home / "via").symlink_to(outside)
        assert "link" in self.refused("ro", "~/via/")

    def test_the_table_is_checked_as_a_whole_with_every_problem_named(self) -> None:
        """The table is checked as a whole with every problem named."""
        new, problems = config.parse_request(
            {
                "paths_ro": ["~/data", "~/data"],
                "paths_rw": "x",
                "programs": ["~/.ssh"],
                "extra": 1,
            },
            self.home,
        )
        assert len(problems) == 4, problems
        assert new.paths_ro == ["~/data"]
        _, problems = config.parse_request(
            {"paths_ro": [f"~/d{i}" for i in range(config.MAX_ENTRIES + 1)]}, self.home
        )
        assert problems

    def test_an_entry_that_vanished_is_skipped_not_an_error_of_the_sandbox(
        self,
    ) -> None:
        """An entry that vanished is skipped not an error of the sandbox."""
        paths, _ = config.from_table({"paths_ro": ["~/data"]})
        shutil.rmtree(self.data)
        resolved = config.resolve(paths, self.home)
        assert (resolved.ro, len(resolved.skipped)) == ((), 1)
        bwrap.sandbox_arguments(bwrap.SandboxSpec(self.work, paths, home=self.home))

    def test_the_switch_must_be_a_boolean_and_a_table_without_it_keeps_the_sandbox_on(
        self,
    ) -> None:
        """The switch must be a boolean and a table without it keeps the sandbox on."""
        _, problems = config.parse_request({"enabled": "no"}, self.home)
        assert len(problems) == 1
        parsed, problems = config.parse_request({"paths_ro": []}, self.home)
        assert (problems, parsed.enabled) == ([], True)
        stored, problems = config.from_table({"enabled": "no"})
        assert stored.enabled is True
        assert len(problems) == 1
        assert (
            config.with_entry(config.SandboxPaths(enabled=False), "ro", "~/x").enabled
            is False
        )

    def test_the_git_switch_is_on_by_default_and_must_be_a_boolean(self) -> None:
        """`protect_git` is on by default, can be switched off, must be a boolean, and is kept by `with_entry`."""
        assert config.SandboxPaths().protect_git is True
        assert config.load(None)[0].protect_git is True
        parsed, problems = config.parse_request({"protect_git": False}, self.home)
        assert (problems, parsed.protect_git) == ([], False)
        _, problems = config.parse_request({"protect_git": "no"}, self.home)
        assert len(problems) == 1
        stored, problems = config.from_table({"protect_git": False})
        assert (problems, stored.protect_git, stored.to_dict()["protect_git"]) == (
            [],
            False,
            False,
        )
        stored, problems = config.from_table({"protect_git": 0})
        assert (stored.protect_git, len(problems)) == (True, 1)
        kept = config.with_entry(config.SandboxPaths(protect_git=False), "ro", "~/x")
        assert kept.protect_git is False

    def test_with_entry_adds_to_the_right_list_once(self) -> None:
        """With entry adds to the right list once."""
        paths = config.with_entry(config.SandboxPaths(), "program", "~/bin/x")
        paths = config.with_entry(paths, "program", "~/bin/x")
        paths = config.with_entry(paths, "ro", "~/data")
        assert (paths.programs, paths.paths_ro, paths.paths_rw) == (
            ["~/bin/x"],
            ["~/data"],
            [],
        )


class LoadTests(HomeCase):
    """The configuration is a parameter: a TOML file or a parsed mapping."""

    def test_a_missing_file_or_table_gives_the_defaults(self) -> None:
        """A missing file or table gives the defaults."""
        sources: list[Path | dict[str, object] | None] = [
            self.base / "missing.toml",
            {},
            None,
        ]
        for source in sources:
            stored, problems = config.load(source)
            assert (stored.empty(), stored.enabled, stored.stored, problems) == (
                True,
                True,
                False,
                [],
            )

    def test_a_file_is_read_and_only_the_sandbox_table_counts(self) -> None:
        """A file is read and only the sandbox table counts."""
        file = self.base / "config.toml"
        file.write_text(
            '[other]\nlevel = "run"\n\n[sandbox]\npaths_ro = ["~/data"]\nprograms = [" ~/tools/bin/tool ", 5, ""]\nenabled = false\n',
            encoding="utf-8",
        )
        stored, problems = config.load(file)
        assert not problems
        assert stored.to_dict() == {
            "paths_ro": ["~/data"],
            "paths_rw": [],
            "programs": ["~/tools/bin/tool"],
            "enabled": False,
            "protect_git": True,
        }

    def test_a_mapping_is_read_like_a_file(self) -> None:
        """A mapping is read like a file."""
        stored, _ = config.load({"sandbox": {"paths_rw": ["~/x"]}})
        assert stored.paths_rw == ["~/x"]
        assert stored.stored

    def test_a_damaged_file_or_table_gives_the_defaults_and_a_problem(self) -> None:
        """A damaged file or table gives the defaults and a problem."""
        file = self.base / "config.toml"
        file.write_text("[sandbox\n", encoding="utf-8")
        stored, problems = config.load(file)
        assert (stored.empty(), len(problems)) == (True, 1)
        stored, problems = config.load({"sandbox": "yes"})
        assert (stored.empty(), len(problems)) == (True, 1)
        _, problems = config.load({"sandbox": {"paths_ro": "x"}})
        assert len(problems) == 1

    def test_at_most_the_maximum_of_entries_is_taken(self) -> None:
        """At most the maximum of entries is taken."""
        stored, _ = config.load(
            {"sandbox": {"paths_ro": [f"~/d{i}" for i in range(50)]}}
        )
        assert len(stored.paths_ro) == config.MAX_ENTRIES


class WideFolderTests(HomeCase):
    """A project folder that is the home folder or the root is never mounted."""

    def test_the_sandbox_does_not_mount_a_project_folder_that_is_the_home_folder_nor_the_root(
        self,
    ) -> None:
        """The sandbox does not mount a project folder that is the home folder nor the root."""
        for folder in (self.home, Path("/"), self.home.parent, self.home / ".ssh"):
            args = bwrap.sandbox_arguments(bwrap.SandboxSpec(folder, home=self.home))
            assert str(folder) not in self.binds(args, "--bind"), folder
            assert not [
                a for a in self.binds(args, "--bind") if a in (str(self.home), "/")
            ], folder
        args = bwrap.sandbox_arguments(bwrap.SandboxSpec(self.home, home=self.home))
        assert self.binds(args, "--tmpfs") == [str(self.home)]

    def test_a_folder_of_several_projects_is_still_mounted(self) -> None:
        """A folder of several projects is still mounted."""
        args = bwrap.sandbox_arguments(
            bwrap.SandboxSpec(self.home / "projects", home=self.home)
        )
        assert str(self.home / "projects") in self.binds(args, "--bind")

    def test_the_reason_names_the_kind_of_folder(self) -> None:
        """The reason names the kind of folder."""
        assert "home folder itself" in bwrap.wide_folder(self.home, self.home)
        assert "root folder" in bwrap.wide_folder(Path("/"), self.home)
        assert "above the home folder" in bwrap.wide_folder(self.home.parent, self.home)
        assert "Credentials" in bwrap.wide_folder(self.home / ".ssh", self.home)
        assert bwrap.wide_folder(self.work, self.home) == ""
