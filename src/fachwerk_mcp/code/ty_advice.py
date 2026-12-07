# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The advice of ty in the write path: a few rules, only what the change brought new, never blocking.

The ty of the project (`fachwerk_mcp.code.ty_setup`) runs as language server with the configuration of the project and the interpreter of the project. The candidate text is
opened on it without being written; the diagnostics of the rules in `ty_setup.RULE_CONCEPTS` that the installed ty knows are compared with those of the text before
(rule and message, position ignored, as for ruff). The severity set in the configuration is ignored: every finding is advice.

ty that is missing, crashes or is too slow never stops a write: the answer says so (`ty not available`, `ty crashed`, `ty timeout`).
Many unresolved imports at once mean that ty does not see the environment of the project: that is said once, not once per import.
"""

from __future__ import annotations

import contextlib
import difflib
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from fachwerk_mcp.code.findings import Finding, new_findings
from fachwerk_mcp.code.ty_hints import TyHints
from fachwerk_mcp.code.ty_setup import IMPORT_RULES
from fachwerk_mcp.lsp.adapters import to_findings
from fachwerk_mcp.lsp.client import Cause, LspUnavailableError
from fachwerk_mcp.lsp.freshness import FILE_CREATED, FILE_DELETED
from fachwerk_mcp.lsp.hub import ROLE_TYPES

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from fachwerk_mcp.code.ty_setup import TySetup
    from fachwerk_mcp.lsp.hub import LspHub

#: hard limit of the whole ty step of one write (seconds)
SECONDS: Final = 5.0
#: what a notice says after the first one of a session and project
OFF_NOTICE: Final = "ty advice off (see `fachwerk` with the topic `info`)"
#: the longest reason in a notice (characters)
REASON_LIMIT: Final = 150
_PATH = re.compile(r"(/[^\s`'\"()]+)")
#: more than ten unresolved imports in one text mean that ty does not see the environment (or that dev packages are missing)
FLOOD: Final = 11
SOURCE: Final = "ty"
LEVEL: Final = "type"


def _line_map(before: str, after: str) -> dict[int, int]:
    """Map the lines (from 1) of the old text that the change left as they were to their place in the new text."""
    old, new = before.splitlines(), after.splitlines()
    moved: dict[int, int] = {}
    for tag, i1, i2, j1, _j2 in difflib.SequenceMatcher(
        None, old, new, autojunk=False
    ).get_opcodes():
        if tag == "equal":
            moved.update({i1 + k + 1: j1 + k + 1 for k in range(i2 - i1)})
    return moved


def fresh_findings(
    now: list[Finding], old: list[Finding], before: str, after: str
) -> list[Finding]:
    """Return the findings of `now` that the old text did not have.

    A finding of the old text on a line the change left alone is matched with the finding of the same rule and message on that line in the new text. Only what is left
    is matched by rule and message alone (`new_findings`), so a new call that stands before an old one with the same message is the one that is reported.
    """
    moved = _line_map(before, after)
    open_old = list(old)
    open_now: list[Finding] = []
    for finding in now:
        twin = next(
            (
                o
                for o in open_old
                if o.key() == finding.key() and moved.get(o.line) == finding.line
            ),
            None,
        )
        if twin is None:
            open_now.append(finding)
        else:
            open_old.remove(twin)
    return new_findings(open_now, open_old)


@dataclass
class TyResult:
    """What the ty step gave: the findings that are new, a line for the report, and why ty gave none (empty: it answered)."""

    findings: list[Finding] = field(default_factory=list)
    line: str = ""
    notice: str = ""


@dataclass(frozen=True)
class Failure:
    """Why ty did not answer: its state (a `Cause`) and the sentence of the client."""

    cause: str
    text: str


@dataclass(frozen=True)
class TyAdvice:
    """The ty step of the gate for one project."""

    hub: LspHub
    setup: TySetup
    root: Path
    hints: TyHints = field(default_factory=TyHints, compare=False)

    @contextlib.contextmanager
    def staged(self, created: Mapping[str, str]) -> Iterator[None]:
        """Have the modules a change creates on the disk for the time of the block (ty resolves an import from the disk only, an open document is not importable).

        The files and the folders made for them are removed again when the block ends, also on an error; ty is told about both.
        """
        made: list[Path] = []
        folders: list[Path] = []
        try:
            for rel, text in created.items():
                path = self.root / rel
                if path.exists():
                    continue
                for parent in reversed(path.relative_to(self.root).parents[:-1]):
                    folder = self.root / parent
                    if not folder.exists():
                        folder.mkdir()
                        folders.append(folder)
                path.write_text(text, encoding="utf-8")
                made.append(path)
            if made:
                self.hub.announce(
                    self.root,
                    [(p.relative_to(self.root).as_posix(), FILE_CREATED) for p in made],
                )
            yield
        finally:
            for path in made:
                path.unlink(missing_ok=True)
            for folder in reversed(folders):
                with contextlib.suppress(OSError):
                    folder.rmdir()
            if made:
                self.hub.announce(
                    self.root,
                    [(p.relative_to(self.root).as_posix(), FILE_DELETED) for p in made],
                )

    def _diagnose(
        self,
        rel: str,
        text: str,
        seconds: float,
        overlay: Mapping[str, str] | None = None,
    ) -> tuple[list[Finding], Failure | None]:
        """Return the findings of the selected rules for a text, or why ty could not answer."""
        try:
            answer = self.hub.operations(self.root, ROLE_TYPES).diagnostics(
                rel, text, overlay=overlay, seconds=seconds
            )
        except LspUnavailableError as exc:
            return [], Failure(str(exc.cause), exc.text())
        if not answer.ok:
            return [], Failure(answer.cause or Cause.UNAVAILABLE, answer.unavailable)
        wanted = set(self.setup.rules)
        found = [
            Finding(f.line, f.code, f.text, LEVEL, f.col, SOURCE, "warning")
            for f in to_findings(answer.value, SOURCE, LEVEL)
            if f.code in wanted
        ]
        return found, None

    def _why(self, failure: Failure) -> str:
        """Return the notice for a ty that did not answer: at most about 250 characters, without paths and log lines.

        The state (`timeout`, `crashed`, `switched off`, `not available`) comes from the client, not from the text. The whole notice is given once per session and
        project, afterwards only the notice `ty advice off`; a ty that answers again starts it over.
        """
        if not self.hub.tell_once(self.root, ROLE_TYPES):
            return OFF_NOTICE
        text = _PATH.sub(lambda m: m.group(1).rsplit("/", 1)[-1], failure.text)
        text = text.splitlines()[0].rstrip(". ") if text else ""
        if len(text) > REASON_LIMIT:
            text = text[: REASON_LIMIT - 3].rstrip() + "..."
        return f"ty {failure.cause}: {text}. The write was not held up; this says nothing about your code."

    def check(
        self,
        rel: str,
        before: str,
        after: str,
        overlay: Mapping[str, str] | None = None,
    ) -> TyResult:
        """Return the advice of ty for a candidate text: the findings the old text did not have (all of them for a read-only check).

        `overlay` are the texts the other files of the same change get: ty sees the text after the whole change, so a name the change creates or renames in another file
        is known. The old text is checked against the disk, which is the state before the change.
        """
        now, failure = self._diagnose(rel, after, SECONDS, overlay)
        if failure:
            return TyResult(
                line=f"{self.setup.origin_text}: not run", notice=self._why(failure)
            )
        self.hub.told_over(self.root, ROLE_TYPES)
        fresh = now
        if now and before and before != after:
            old, failure = self._diagnose(rel, before, SECONDS)
            if failure:
                return TyResult(
                    line=f"{self.setup.origin_text}: not run",
                    notice=self._why(failure),
                )
            fresh = fresh_findings(now, old, before, after)
        imports = [f for f in fresh if f.code in IMPORT_RULES]
        if len(imports) >= FLOOD:
            fresh = self.hints.annotate(
                [f for f in fresh if f.code not in IMPORT_RULES], after
            )
            notice = f"ty: environment not found or incomplete, advice unreliable ({len(imports)} imports cannot be resolved; check `fachwerk` with the topic `status` and `fachwerk` with the topic `info`)."
            return TyResult(
                fresh, f"{self.setup.origin_text}: {len(fresh)} new findings", notice
            )
        fresh = self.hints.annotate(fresh, after)
        return TyResult(fresh, f"{self.setup.origin_text}: {len(fresh)} new findings")
