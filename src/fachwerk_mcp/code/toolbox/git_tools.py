# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The tool that looks at the git repository of the project: `check_changed`.

It only reads. Files that look like credentials (`FileAccess.is_secret`) never appear in an answer. `git` itself (one read-only call of the program) and `_changed_python`
are shared with the other topic modules through `ToolboxSurface`.
"""

from __future__ import annotations

import re
import subprocess  # nosec B404 - `git` with arguments the tools build, no shell

from fachwerk_mcp.code.toolbox.constants import MAX_CHECKED
from fachwerk_mcp.code.toolbox.helpers import ToolError, clip
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

#: the start of every answer of `git` that failed (the callers look for it)
GIT_FAILED = "git failed"
#: seconds a git call may take
GIT_SECONDS = 20
#: git options that keep a call read-only and keep the repository's own configuration from starting programs (a file system monitor, a text conversion)
GIT_SAFE_OPTIONS = ("-c", "core.fsmonitor=false")
#: a line of a report of `check` that says findings are open (`universal lint: 3 new findings`, `, 2 advice`)
OPEN_FINDINGS = re.compile(r"lint: [1-9]\d* new findings|, [1-9]\d* advice")
#: most files `check_changed` names as not checked
LISTED_NAMES = 6
#: most characters of the answer of `check_changed`
DIFF_LIMIT = 12000
DETAIL_LIMIT = 1500


class GitTools(ToolboxSurface):
    """The git based tool of the toolbox and its helpers."""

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

    def _hidden_path(self, rel: str) -> bool:
        """Tell whether a path of git must not be shown (secret files)."""
        name = rel.rsplit(" -> ", maxsplit=1)[-1].strip().strip('"')
        try:
            return bool(name) and self.files.is_secret(name)
        except ToolError:
            return True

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
