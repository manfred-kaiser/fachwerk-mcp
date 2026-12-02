# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Helpers for running the tests of a project: which tests a change affects, and the failures of a run with file, line and definition.

Both parts only look at the index and at the text of a test run; nothing is started here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

MAX_TARGETS = 20
MIN_NAME = 5
MAX_FAILURES = 8
MAX_FRAMES = 3
FRAME = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+), in (?P<func>.+)$')
UNITTEST_HEAD = re.compile(r"^(?P<kind>FAIL|ERROR): (?P<name>.+)\Z")
PYTEST_HEAD = re.compile(r"^_{3,} (?P<name>.+?) _{3,}$")
PYTEST_FRAME = re.compile(r"^(?P<path>[\w./-]+\.py):(?P<line>\d+): (?P<message>.*)$")
RAN_LINE = re.compile(r"^Ran \d+ test")


@dataclass
class Failure:
    """A test that failed: its name, the kind (FAIL, ERROR), the first line of the message and the frames inside the project `(file, line, function)` from the test inwards."""

    name: str
    kind: str = "FAIL"
    message: str = ""
    frames: list[tuple[str, int, str]] = field(default_factory=list)


def target_of(rel: str, *, dotted: bool) -> str:
    """Return the argument for the test runner that runs the tests of a file: the dotted module for `manage.py test` (`tests.test_x`), the path for pytest."""
    if not dotted:
        return rel
    return rel.removesuffix(".py").replace("/", ".")


def affected_tests(
    files: Mapping[str, Any],
    changed: list[str],
    targets_of: Callable[[str], set[str]],
    is_test: Callable[[str], bool],
) -> dict[str, str]:
    """Return the test files a change affects, each with the reason: the changed file is a test, a test imports the changed module, or a test names a definition of the changed file that no other file defines (a name of at least five characters)."""
    found: dict[str, str] = {}
    defined: dict[str, int] = {}
    for record in files.values():
        for symbol in record["symbols"]:
            defined[symbol["n"]] = defined.get(symbol["n"], 0) + 1
    tests = {rel: record for rel, record in files.items() if is_test(rel)}
    for rel in changed:
        record = files.get(rel)
        if record is None:
            continue
        if rel in tests:
            found.setdefault(rel, "changed")
            continue
        modules = targets_of(rel)
        names = {
            s["n"]
            for s in record["symbols"]
            if "." not in s["q"] and len(s["n"]) >= MIN_NAME and defined[s["n"]] == 1
        }
        for test, body in sorted(tests.items()):
            imported = next(
                (
                    module
                    for module in modules
                    if any(
                        i == module or i.startswith(module + ".") for i in body["imps"]
                    )
                ),
                "",
            )
            if imported:
                found.setdefault(test, f"imports {Path(rel).name}")
                continue
            named = sorted(names & set(body["uses"]))
            if named:
                found.setdefault(test, f"names {named[0]} from {Path(rel).name}")
    return found


def _project_frames(
    lines: list[str],
    root: str,
) -> list[tuple[str, int, str]]:
    """Return the frames of a traceback that lie inside the project, as relative path, line and function."""
    frames: list[tuple[str, int, str]] = []
    base = Path(root).resolve()
    for text in lines:
        match = FRAME.match(text)
        if match is None:
            continue
        try:
            rel = Path(match.group("path")).resolve().relative_to(base).as_posix()
        except (ValueError, OSError):
            continue
        frames.append((rel, int(match.group("line")), match.group("func")))
    return frames


def _message(lines: list[str]) -> str:
    """Return the first line of the exception text: the first line that is not indented after the last frame of the traceback."""
    last = max((i for i, text in enumerate(lines) if FRAME.match(text)), default=-1)
    for text in lines[last + 1 :]:
        if (
            text.strip()
            and not text.startswith((" ", "\t"))
            and not set(text) <= {"^", "~", " "}
        ):
            return text.strip()[:200]
    return ""


def parse_failures(output: str, root: str) -> list[Failure]:
    """Return the failures of a test run (unittest, as run by `manage.py test`, or pytest): name, message and the frames inside the project."""
    lines = output.splitlines()
    heads = [UNITTEST_HEAD.match(text) or PYTEST_HEAD.match(text) for text in lines]
    failures: list[Failure] = []
    for index, match in enumerate(heads):
        if match is None:
            continue
        end = next(
            (
                i
                for i in range(index + 1, len(lines))
                if lines[i].startswith("====")
                or RAN_LINE.match(lines[i])
                or heads[i] is not None
            ),
            len(lines),
        )
        block = lines[index + 1 : end]
        frames = _project_frames(block, root)
        failure = Failure(
            match.group("name"),
            match.groupdict().get("kind") or "FAIL",
            _message(block),
            frames,
        )
        if (
            not frames
        ):  # pytest: `E ` lines say what failed, `path:line: message` lines where
            failure.message = next(
                (t[1:].strip()[:200] for t in block if t.startswith("E ")),
                "",
            )
            for text in block:
                found = PYTEST_FRAME.match(text)
                if found:
                    failure.message = failure.message or found.group("message")[:200]
                    failure.frames.append(
                        (found.group("path"), int(found.group("line")), ""),
                    )
        failures.append(failure)
    return failures


def render_failures(
    failures: list[Failure],
    owner_of: Callable[[str, int], str],
    is_test: Callable[[str], bool],
) -> str:
    """Return the failures as lines: the test with its message, the place in the test and the last place in the code under test (file, line, definition)."""
    if not failures:
        return ""
    out = [f"Failures ({len(failures)}):"]
    for failure in failures[:MAX_FAILURES]:
        out.append(f"- {failure.name}: {failure.message or failure.kind}")
        shown = [f for f in failure.frames if is_test(f[0])][:1]
        shown += [f for f in reversed(failure.frames) if not is_test(f[0])][:1]
        for rel, line, _func in shown:
            role = "Test" if is_test(rel) else "Code"
            out.append(f"    {role}: {rel}:{line} in {owner_of(rel, line)}")
    if len(failures) > MAX_FAILURES:
        out.append(f"[{len(failures) - MAX_FAILURES} more]")
    return "\n".join(out)


COVERAGE_HEAD = re.compile(r"^(=+ tests coverage =+|-+ coverage: .*-+)$")
SUMMARY_LINE = re.compile(r"^=+ .* in \d+(\.\d+)?s.*=+$")
COVERAGE_FAILED = re.compile(r"^(FAIL )?Required test coverage .*")


def drop_coverage_report(output: str) -> str:
    """Return the output of a test run without the coverage table, which the model never needs and which can fill the whole answer.

    The table sits between its header and the summary line of the run. A line that says the required coverage was not reached is kept, and a note says what was left out.
    """
    kept: list[str] = []
    skipping = False
    for line in output.splitlines():
        if not skipping and COVERAGE_HEAD.match(line):
            skipping = True
            kept.append("(coverage report left out)")
            continue
        if skipping:
            if SUMMARY_LINE.match(line):
                skipping = False
                kept.append(line)
            elif COVERAGE_FAILED.match(line):
                kept.append(line)
            continue
        kept.append(line)
    return "\n".join(kept)
