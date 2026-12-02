# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# ruff: noqa: FBT001, FBT002
# A boolean parameter of a tool is part of the tool schema, so it stays positional.
"""The tools that look at the git repository of the project: `git_history`, `git_status`, `git_diff` and `check_changed`.

They only read. Files that look like credentials (`FileAccess.is_secret`) never appear in an answer. `git` itself (one read-only call of the program) and `_changed_python`
are shared with the other topic modules through `ToolboxSurface`.
"""

from __future__ import annotations

import difflib
import re
import subprocess  # nosec B404 - `git` with arguments the tools build, no shell
import time

from fachwerk_mcp.code.toolbox.constants import (
    MAX_CHECKED,
    MAX_NEW_DIFFS,
    MAX_NEW_LINES,
)
from fachwerk_mcp.code.toolbox.helpers import ToolError, clip
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

#: the start of every answer of `git` that failed (the callers look for it)
GIT_FAILED = "git failed"
#: seconds a git call may take
GIT_SECONDS = 20
#: git options that keep a call read-only and keep the repository's own configuration from starting programs (a file system monitor, a text conversion)
GIT_SAFE_OPTIONS = ("-c", "core.fsmonitor=false")
#: the form of a diff the filter of secret files relies on: `a/` and `b/` in front of the paths (the user's `diff.noprefix` or `diff.mnemonicPrefix` would change them) and no renames (a
#: renamed file would be named by its old path only)
DIFF_FORM = ("--src-prefix=a/", "--dst-prefix=b/", "--no-renames")
#: what the first letter of a status row of git stands for
STATUS_KINDS = {
    "M": "modified",
    "A": "new, staged",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "U": "conflict",
    "?": "new, untracked",
}
#: a line of a report of `check` that says findings are open (`lint: 3 open`, `types: 2 open (mypy)`)
OPEN_FINDINGS = re.compile(r"(lint|types): [1-9]\d* open")
#: most untracked files a diff of the whole project lists by name
LISTED_NEW_FILES = 30
#: most files `check_changed` names as not checked
LISTED_NAMES = 6
#: most characters of the answer of `git_diff` and `check_changed`
DIFF_LIMIT = 12000
DETAIL_LIMIT = 1500


class GitTools(ToolboxSurface):
    """The git tools of the toolbox."""

    def git(self, arguments: list[str]) -> str:
        """Run a read-only git command in the project root and return its output, or a text that starts with `git failed`."""
        command = [
            "git",
            "-C",
            str(self.root),
            *GIT_SAFE_OPTIONS,
            *arguments,
        ]
        try:
            done = subprocess.run(  # noqa: S603  # nosec B603 - arguments built by the tools, no shell
                command,
                capture_output=True,
                text=True,
                timeout=GIT_SECONDS,
                check=False,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"{GIT_FAILED}: {error}"
        return (
            done.stdout
            if done.returncode == 0
            else f"{GIT_FAILED}: {done.stderr.strip()[:200]}"
        )

    def git_history(self, path: str, line: int = 0) -> str:
        """Show who last changed a line (blame) and the last commits of a file.

        Use it to learn why code looks the way it does. Returns the commit, date, author and subject of the line (with `line`) and the last six commits of the file.

        Args:
            path: the file, relative to the project
            line: the line to blame (0: only the last commits of the file)

        """
        rel = self.files.rel(path)
        out: list[str] = []
        if line > 0:
            blame = self.git(
                ["blame", "-L", f"{line},{line}", "--porcelain", "--", rel],
            )
            fields = {
                key: value
                for key, _, value in (
                    row.partition(" ") for row in blame.splitlines()[1:]
                )
                if key in {"author", "author-time", "summary"}
            }
            commit = blame.split(" ", 1)[0][:9]
            if fields.get("author-time", "").isdigit():
                fields["author-time"] = time.strftime(
                    "%Y-%m-%d",
                    time.gmtime(int(fields["author-time"])),
                )
            out.append(
                f"Line {line}: commit {commit} {fields.get('author-time', '')} {fields.get('author', '')}: {fields.get('summary', blame[:120])}",
            )
        log = self.git(
            [
                "log",
                "-n",
                "6",
                "--date=short",
                "--format=%h %ad %an: %s",
                "--",
                rel,
            ],
        )
        out.append("Last commits of the file:\n" + (log.strip() or "none"))
        return clip("\n".join(out))

    def git_status(self) -> str:
        """Show what changed in the project since the last commit: the branch, changed and new files (one line each, with the kind of change).

        Use it at the start of a task and before you finish. Files that look like credentials are left out.
        """
        out = self.git(["status", "--porcelain=v1", "--branch"]).strip("\n")
        if not out:
            return "Not a git project, or git printed nothing."
        if out.startswith(GIT_FAILED):
            return out
        rows = out.splitlines()
        head = rows[0][3:] if rows[0].startswith("## ") else ""
        branch, _, tracking = head.partition("...")
        lines = [
            f"Branch: {branch or 'unnamed'}"
            + (f" (upstream: {tracking})" if tracking else ""),
        ]
        for row in rows[1:]:
            path = row[3:]
            if self._hidden_path(path):
                continue
            kind = STATUS_KINDS.get(row[:2].strip()[:1], "modified")
            lines.append(f"{kind}: {path}")
        if len(lines) == 1:
            lines.append("No changes since the last commit.")
        return clip("\n".join(lines))

    def _hidden_path(self, rel: str) -> bool:
        """Tell whether a path of git must not be shown (secret files)."""
        name = rel.rsplit(" -> ", maxsplit=1)[-1].strip().strip('"')
        try:
            return bool(name) and self.files.is_secret(name)
        except ToolError:
            return True

    def _new_file_diffs(self, names: list[str]) -> list[str]:
        """Return new, untracked files as diffs against an empty file (the first `MAX_NEW_DIFFS`, `MAX_NEW_LINES` lines each); a file that cannot be read as text is left out."""
        parts: list[str] = []
        for name in names[:MAX_NEW_DIFFS]:
            try:
                lines = self.files.read(name).splitlines(keepends=True)
            except (ToolError, ValueError):
                continue
            body = "".join(
                difflib.unified_diff(
                    [],
                    lines[:MAX_NEW_LINES],
                    "/dev/null",
                    f"b/{name}",
                ),
            )
            more = len(lines) - MAX_NEW_LINES
            parts.append(
                f"diff --git a/{name} b/{name}\nnew file (untracked)\n{body}"
                + (f"\n[+{more} more lines]" if more > 0 else ""),
            )
        return parts

    def git_diff(self, path: str = "", staged: bool = False) -> str:
        """Show the changes since the last commit as a diff; new files are listed at the end, with `path` as a diff against an empty file.

        Args:
            path: only this file or folder (new files in it as a diff)
            staged: only what is staged for the commit

        """
        arguments = [
            "diff",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            *DIFF_FORM,
            "-U2",
        ]
        if staged:
            arguments.append("--cached")
        rel = self.files.rel(path) if path else ""
        scoped = bool(rel) and rel != "."
        pathspec = ["--", rel] if scoped else []
        text = self.git([*arguments, *pathspec])
        if text.startswith(GIT_FAILED):
            return text
        sections = re.split(r"(?m)^(?=diff --git )", text)
        tracked = "".join(
            part
            for part in sections
            if part.strip()
            and not self._hidden_path(
                (re.match(r"diff --git a/(\S+)", part) or ["", ""])[1],
            )
        ).strip()
        parts = [tracked] if tracked else []
        if not staged:
            listing = [
                name
                for name in self.git(
                    ["ls-files", "--others", "--exclude-standard", *pathspec],
                ).splitlines()
                if not self._hidden_path(name)
            ]
            rest = listing
            if scoped:
                parts.extend(self._new_file_diffs(listing))
                rest = listing[MAX_NEW_DIFFS:]
            if rest:
                parts.append(
                    ("More new files" if scoped else "New files")
                    + " (untracked): "
                    + ", ".join(rest[:LISTED_NEW_FILES])
                    + (" ..." if len(rest) > LISTED_NEW_FILES else ""),
                )
        return clip(
            "\n\n".join(parts) or "No changes to tracked files.",
            DIFF_LIMIT,
        )

    def _changed_python(self, prefix: str = "") -> list[str]:
        """Return the Python files changed or new since the last commit (not the hidden ones), in a folder when `prefix` is given."""
        listed = self.git(["diff", "--name-only", "HEAD"])
        if listed.startswith(GIT_FAILED):
            listed = ""
        listed += "\n" + self.git(["ls-files", "--others", "--exclude-standard"])
        return sorted(
            {
                name.strip()
                for name in listed.splitlines()
                if name.strip().endswith(".py")
                and not self._hidden_path(name)
                and self.files.exists(name.strip())
                and (
                    not prefix
                    or name.strip() == prefix
                    or name.strip().startswith(prefix + "/")
                )
            },
        )

    def check_changed(self, path: str = "") -> str:
        """Check the Python files that changed or are new since the last commit, as `check` does (one line per file, details only for findings; at most 12 files per call).

        Use it before you finish a task, over everything you touched.

        Args:
            path: only files in this folder, or this file

        """
        prefix = self.files.rel(path) if path else ""
        names = self._changed_python("" if prefix == "." else prefix)
        if not names:
            return "No changed Python files" + (f" in {path}." if path else ".")
        rows: list[str] = []
        for name in names[:MAX_CHECKED]:
            report = self.check(name).strip()
            head, _, detail = report.partition("\n")
            rows.append(head)
            if detail.strip() and OPEN_FINDINGS.search(head):
                rows.append(clip(detail, DETAIL_LIMIT))
        rest = names[MAX_CHECKED:]
        head = f"{len(names)} changed Python files" + (
            f", {MAX_CHECKED} checked:" if rest else ":"
        )
        tail = (
            f"\n[{len(rest)} more not checked: {', '.join(rest[:LISTED_NAMES])}{' ...' if len(rest) > LISTED_NAMES else ''}; narrow down with path]"
            if rest
            else ""
        )
        return clip(head + "\n" + "\n".join(rows) + tail, DIFF_LIMIT)
