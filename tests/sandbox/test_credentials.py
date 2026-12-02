# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The files of a project that look like credentials: the walk goes into dot folders and skips the huge trees."""

from __future__ import annotations

import fnmatch
from pathlib import PurePosixPath

from fachwerk_mcp.projects.paths import DEFAULT_PROTECTED
from fachwerk_mcp.sandbox import bwrap, credentials, runner
from tests.sandbox.support import TempCase, needs_bwrap, real_state


def is_secret(rel: str) -> bool:
    """Tell whether a part of the path matches a protected pattern (like `FileAccess.is_secret`)."""
    return any(
        fnmatch.fnmatchcase(part, pattern)
        for part in PurePosixPath(rel).parts
        for pattern in (*DEFAULT_PROTECTED, ".git")
    )


class CredentialTests(TempCase):
    """What the walk finds."""

    def make(self, *names: str) -> None:
        """Create files (and their folders) below the base folder."""
        for name in names:
            path = self.base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")

    def found(self) -> tuple[str, ...]:
        """Return what the walk finds."""
        return credentials.credential_files(self.base, is_secret)

    def test_files_in_hidden_and_nested_folders_are_found(self) -> None:
        """A `.env` in a dot folder and a key in a deep folder are found, plain files are not."""
        self.make(
            ".env",
            ".config/x/.env",
            "a/b/c/server.pem",
            ".hidden/deep/id_rsa",
            "a/plain.txt",
            ".config/x/settings.toml",
        )
        assert self.found() == (
            ".config/x/.env",
            ".env",
            ".hidden/deep/id_rsa",
            "a/b/c/server.pem",
        )

    def test_the_huge_trees_are_not_entered(self) -> None:
        """Nothing below `.git`, `node_modules`, caches and `.venv` is looked at."""
        self.make(
            ".git/config",
            "node_modules/p/.env",
            ".venv/lib/x/.env",
            "sub/__pycache__/.env",
            ".mypy_cache/.env",
            ".env",
        )
        assert self.found() == (".env",)

    def test_a_virtual_environment_is_found_by_its_cfg_whatever_its_name(self) -> None:
        """A virtual environment called `.env` is not covered (it would break the interpreter) and not entered."""
        self.make(".env/pyvenv.cfg", ".env/bin/python", "other/.env")
        assert self.found() == ("other/.env",)

    def test_a_secret_folder_is_covered_as_a_whole(self) -> None:
        """A folder that is secret by its name is one entry; what is below is not listed."""
        self.make(".env.d/a.txt", ".env.d/deep/b.txt")
        assert self.found() == (".env.d",)

    def test_links_are_not_followed(self) -> None:
        """A link to a folder is not entered; a link to a file is not listed (the sandbox covers the target)."""
        self.make("real/.env", "x.txt")
        (self.base / "alias").symlink_to(self.base / "real")
        (self.base / "link.pem").symlink_to(self.base / "x.txt")
        assert self.found() == ("real/.env",)

    def test_a_git_file_of_a_worktree_is_left_alone(self) -> None:
        """The `.git` file of a worktree is no credential (it is read only instead)."""
        self.make(".git", "sub/.git")
        assert not self.found()

    def test_a_skipped_folder_is_a_parameter(self) -> None:
        """The skipped names can be given."""
        self.make("build/.env", "src/.env")
        assert credentials.credential_files(self.base, is_secret, {"build"}) == (
            "src/.env",
        )

    def test_the_cost_is_one_check_per_entry_outside_the_skipped_trees(self) -> None:
        """A tree with many files below a skipped folder costs nothing; the others one call per entry."""
        for number in range(50):
            self.make(f"node_modules/p{number}/f.js", f"src/d{number}/f.py")
        calls: list[str] = []

        def counting(rel: str) -> bool:
            calls.append(rel)
            return is_secret(rel)

        credentials.credential_files(self.base, counting)
        assert (
            len(calls) == 1 + 50 + 50
        )  # `src`, its folders, their files; node_modules is skipped
        assert not any(rel.startswith("node_modules/") for rel in calls)

    def test_a_missing_folder_gives_nothing(self) -> None:
        """A folder that cannot be read is skipped, not an error."""
        assert not credentials.credential_files(self.base / "gone", is_secret)


@needs_bwrap
class CoveredInTheSandboxTests(TempCase):
    """What the walk finds is empty inside the sandbox."""

    def test_nested_credentials_are_empty_for_a_command(self) -> None:
        """A `.env` in a dot folder and a secret folder cannot be read; other files can."""
        work = self.base / "work"
        (work / ".config" / "x").mkdir(parents=True)
        (work / ".config" / "x" / ".env").write_text("TOKEN=abc", encoding="utf-8")
        (work / ".config" / "x" / "ok.txt").write_text("plain", encoding="utf-8")
        (work / ".env.d").mkdir()
        (work / ".env.d" / "a.txt").write_text("TOKEN=def", encoding="utf-8")
        hidden = credentials.credential_files(work, is_secret)
        spec = bwrap.SandboxSpec(work, home=self.base / "home", hidden=hidden)
        run = runner.run_project_command
        assert "TOKEN" not in run(real_state(), spec, "python3", "cat .config/x/.env")
        assert "TOKEN" not in run(real_state(), spec, "python3", "cat .env.d/a.txt")
        assert "plain" in run(real_state(), spec, "python3", "cat .config/x/ok.txt")
        assert "TOKEN=abc" in (work / ".config" / "x" / ".env").read_text(
            encoding="utf-8"
        )
