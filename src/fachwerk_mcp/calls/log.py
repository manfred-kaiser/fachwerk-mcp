# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Local log of the tool calls of external clients.

One JSON line per call: tool, time, how long the call waited and ran, the result (ok, refused, error, timeout, abandoned) and a short reason code.
**Never** contents: no arguments, no file names, no code, no messages (a message may quote lines of the project) and no tokens; only sizes and the
reason code. The one thing derived from the arguments is a short digest (`args_digest`): equal calls give equal digests, which is how the evaluation finds
repeated calls; the arguments cannot be read from it. A tool name that does not have the shape of a tool name is logged as `unknown`, and the project root is stored as a short hash. The log helps to find failures. It lives in
the state directory the caller passes (`Dirs.state`), mode 0600, is rotated at `MAX_BYTES` (one old file is kept) and never breaks a call: a log that
cannot be written is skipped.

`FACHWERK_MCP_CALL_LOG` names another file; `off` switches the log off.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

ENV = "FACHWERK_MCP_CALL_LOG"
MAX_BYTES = 5_000_000
FILE_NAME = "mcp-calls.jsonl"
#: kinds of an end: the call worked, a tool refused it (gate, rules), it failed, ran out of time, was abandoned or found the project busy
KINDS = ("ok", "refused", "error", "timeout", "abandoned", "busy")
_LOCK = threading.Lock()
_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
#: the shape of the name of a step (a tool and a few words, never free text)
_STEP_NAME = re.compile(r"[a-z0-9][a-z0-9 _:.+()-]{0,39}")
#: (reason code, pattern of the message): the first match wins; the message itself is never stored
_REASONS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("abandoned", re.compile(r"abandoned|timed out|time limit", re.IGNORECASE)),
    ("busy", re.compile(r"still running|still busy|\bbusy\b", re.IGNORECASE)),
    (
        "outside_root",
        re.compile(
            r"outside (?:of )?the (?:project|root)|symbolic link|symlink",
            re.IGNORECASE,
        ),
    ),
    ("secret", re.compile(r"secret|credentials", re.IGNORECASE)),
    (
        "stale_file",
        re.compile(
            r"changed since you (?:last )?read|read the file again", re.IGNORECASE
        ),
    ),
    ("syntax", re.compile(r"not valid python|syntax", re.IGNORECASE)),
    (
        "structure",
        re.compile(
            r"outside (?:of )?what was (?:meant|intended)|structure comparison",
            re.IGNORECASE,
        ),
    ),
    ("still_used", re.compile(r"still used in", re.IGNORECASE)),
    ("gate_lint", re.compile(r"ruff|\blint", re.IGNORECASE)),
    ("gate_types", re.compile(r"mypy|type check|type error", re.IGNORECASE)),
    (
        "no_match",
        re.compile(
            r"does not occur|matches nowhere|old_string (?:occurs|matches) \d+",
            re.IGNORECASE,
        ),
    ),
    ("placeholder", re.compile(r"placeholder comment", re.IGNORECASE)),
    (
        "wrong_name",
        re.compile(r"but .+ is to be replaced|to rename use", re.IGNORECASE),
    ),
    ("too_many", re.compile(r"\bat most \d+\b", re.IGNORECASE)),
    (
        "not_found",
        re.compile(r"not found|does not exist|no match|no definition", re.IGNORECASE),
    ),
    ("ambiguous", re.compile(r"ambiguous|not unique", re.IGNORECASE)),
    ("arguments", re.compile(r"argument|parameter|must be|missing", re.IGNORECASE)),
    ("language_server", re.compile(r"language server", re.IGNORECASE)),
    (
        "no_permission",
        re.compile(
            r"not allowed|no permission|read-only|permission denied", re.IGNORECASE
        ),
    ),
)


def log_path(state_dir: Path) -> Path | None:
    """Return the log file below `state_dir` (None: the log is off); `FACHWERK_MCP_CALL_LOG` overrides it."""
    named = os.environ.get(ENV, "")
    if named.lower() == "off":
        return None
    if named:
        return Path(named)
    return state_dir / FILE_NAME


def classify(message: str) -> str:
    """Return the reason code of a refusal or an error message (`other` when no rule fits); the message is not kept."""
    for code, pattern in _REASONS:
        if pattern.search(message):
            return code
    return "other"


def root_key(root: Path | str) -> str:
    """Return a short key of a project folder (the folder name itself is not logged)."""
    return hashlib.sha256(str(root).encode()).hexdigest()[:8]


def safe_tool_name(tool: str) -> str:
    """Return the tool name when it has the shape of one (snake_case, at most 64 characters), else `unknown`, so no free text can reach the log through it."""
    return tool if _TOOL_NAME.fullmatch(tool) else "unknown"


def args_digest(arguments: Mapping[str, object]) -> str:
    """Return a short digest of the arguments of a call (8 hex digits): equal arguments give the same value, the arguments cannot be read from it."""
    data = json.dumps(arguments, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()[:8]


@dataclass(frozen=True)
class Outcome:
    """How one call ended; only sizes and numbers, plus a message that is classified and then dropped."""

    kind: str
    seconds: float
    waited: float = 0.0
    message: str = ""
    args_chars: int = 0
    result_chars: int = 0
    args_key: str = ""
    #: seconds per step of the call (names of steps only, see `fachwerk_mcp.code.timing`); None: not measured
    steps: Mapping[str, float] | None = None


def record(tool: str, outcome: Outcome, *, state_dir: Path, root: Path | str) -> None:
    """Append one line; every error is swallowed (a call must never fail because of its log).

    `outcome.message` is only classified into a reason code; it is not stored.
    """
    try:
        path = log_path(state_dir)
        if path is None:
            return
        kind = outcome.kind
        line = {
            "t": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "tool": safe_tool_name(tool),
            "root": root_key(root),
            "kind": kind if kind in KINDS else "error",
            "ok": kind == "ok",
            "sec": round(outcome.seconds, 3),
            "wait": round(outcome.waited, 3),
            "reason": "" if kind == "ok" else classify(outcome.message),
            "args": int(outcome.args_chars),
            "out": int(outcome.result_chars),
        }
        if outcome.args_key:
            line["key"] = outcome.args_key
        if outcome.steps:
            line["steps"] = {
                str(name): round(float(seconds), 2)
                for name, seconds in outcome.steps.items()
                if _STEP_NAME.fullmatch(str(name))
            }
        data = (json.dumps(line, separators=(",", ":")) + "\n").encode()
        with _LOCK:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _rotate(path)
            fd = os.open(
                path,
                os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW,
                0o600,
            )
            try:
                os.fchmod(fd, 0o600)
                os.write(fd, data)
            finally:
                os.close(fd)
    except (OSError, ValueError, TypeError):
        return


def _rotate(path: Path) -> None:
    """Move a log that grew over `MAX_BYTES` to `<name>.1` (the older copy is replaced)."""
    with contextlib.suppress(OSError):
        if path.stat().st_size >= MAX_BYTES:
            path.replace(path.with_name(path.name + ".1"))


def read_records(path: Path) -> Iterator[dict[str, object]]:
    """Yield the lines of a log file that can be read (a damaged line is skipped)."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for row in text.splitlines():
        try:
            data = json.loads(row)
        except ValueError:
            continue
        if isinstance(data, dict):
            yield data


def _percentile(values: list[float], share: float) -> float:
    """Return the value below which `share` (0 to 1) of the sorted values lie."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def _number(row: dict[str, object], key: str) -> float:
    """Return a numeric field of a record (0 when it is missing or damaged)."""
    value = row.get(key, 0)
    return float(value) if isinstance(value, int | float) else 0.0


def summarize(records: Iterable[dict[str, object]]) -> str:
    """Return a table per tool (calls, share that worked, median and slow run time, longest wait) and the most frequent reasons of refusals and errors."""
    rows = list(records)
    if not rows:
        return "No calls in the log."
    per_tool: dict[str, list[dict[str, object]]] = {}
    reasons: dict[tuple[str, str, str], int] = {}
    for row in rows:
        tool = str(row.get("tool", "?"))
        per_tool.setdefault(tool, []).append(row)
        if not row.get("ok"):
            key = (tool, str(row.get("kind", "?")), str(row.get("reason", "")))
            reasons[key] = reasons.get(key, 0) + 1
    lines = [
        f"{len(rows)} calls, {sum(bool(r.get('ok')) for r in rows)} without error.",
        "",
        f"{'Tool':<22}{'Calls':>8}{'ok %':>6}{'Median s':>10}{'p95 s':>8}{'Max wait s':>12}",
    ]
    for tool in sorted(per_tool):
        calls = per_tool[tool]
        seconds = [_number(r, "sec") for r in calls]
        waits = [_number(r, "wait") for r in calls]
        good = round(100 * sum(bool(r.get("ok")) for r in calls) / len(calls))
        lines.append(
            f"{tool:<22}{len(calls):>8}{good:>6}{_percentile(seconds, 0.5):>10.2f}{_percentile(seconds, 0.95):>8.2f}{max(waits):>12.2f}",
        )
    if reasons:
        lines += ["", "Refusals and errors (tool, kind, reason, count):"]
        for (tool, kind, reason), count in sorted(
            reasons.items(),
            key=lambda item: -item[1],
        ):
            lines.append(f"  {tool:<22}{kind:<10}{reason or '-':<18}{count:>5}")
    return "\n".join(lines)


#: calls at least this long (seconds) count as slow in the evaluation
SLOW_SECONDS = 5.0
#: a read of the same thing this often (same tool, same arguments, same project) is listed as repeated
REPEAT_MIN = 3
#: the tools whose repetition is worth a note (they only read: an answer that was not used or was lost)
READ_TOOLS = frozenset(
    {
        "code_read",
        "code_find",
        "code_grep",
        # the names of the tools before 0.3.0, for the log of earlier sessions
        "code_read_file",
        "code_read_symbol",
        "code_outline",
        "code_find_symbol",
        "code_find_references",
    }
)
LISTED = 10


def slow_calls(rows: Iterable[dict[str, object]], seconds: float = SLOW_SECONDS) -> str:
    """Return the slowest calls at or above `seconds` (tool, run time, wait, result), or an empty string when there are none."""
    slow = sorted(
        (r for r in rows if _number(r, "sec") >= seconds),
        key=lambda r: -_number(r, "sec"),
    )
    if not slow:
        return ""
    lines = [f"Slow calls (at least {seconds:g} s, the slowest {LISTED}):"]
    for r in slow[:LISTED]:
        lines.append(
            f"  {r.get('t', '?')}  {r.get('tool', '?')!s:<22}{_number(r, 'sec'):>8.1f} s run, {_number(r, 'wait'):.1f} s wait, {r.get('kind', '?')}"
        )
        biggest = _biggest_steps(r)
        if biggest:
            lines.append(f"      mostly: {biggest}")
    return "\n".join(lines)


def _biggest_steps(row: dict[str, object]) -> str:
    """Return the three longest steps of a call (`pylint 6.8 s, mypy 1.0 s, rest 0.4 s`), or an empty string when the line has no steps."""
    steps = row.get("steps")
    if not isinstance(steps, dict):
        return ""
    ranked = sorted(
        ((_number(steps, str(name)), str(name)) for name in steps),
        reverse=True,
    )
    return ", ".join(f"{name} {seconds:.1f} s" for seconds, name in ranked[:3])


def repeated_calls(rows: Iterable[dict[str, object]]) -> str:
    """Return the read calls that were made at least `REPEAT_MIN` times with the same arguments in the same project, or an empty string when there are none."""
    counts: dict[tuple[str, str, str], int] = {}
    for row in rows:
        tool, key = str(row.get("tool", "")), str(row.get("key", ""))
        if tool in READ_TOOLS and key:
            ident = (tool, str(row.get("root", "")), key)
            counts[ident] = counts.get(ident, 0) + 1
    repeated = sorted(
        ((n, ident) for ident, n in counts.items() if n >= REPEAT_MIN), reverse=True
    )
    if not repeated:
        return ""
    lines = [f"Repeated reads (the same call at least {REPEAT_MIN} times):"]
    lines += [
        f"  {tool:<22}project {root}  call {key}  {count}x"
        for count, (tool, root, key) in repeated[:LISTED]
    ]
    return "\n".join(lines)


def report(
    rows: Iterable[dict[str, object]], slow_seconds: float = SLOW_SECONDS
) -> str:
    """Return the whole evaluation: the table per tool, refusals and errors, slow calls and repeated reads."""
    kept = list(rows)
    parts = [summarize(kept), slow_calls(kept, slow_seconds), repeated_calls(kept)]
    return "\n\n".join(part for part in parts if part)
