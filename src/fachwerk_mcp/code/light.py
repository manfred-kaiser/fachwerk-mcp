# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The profile `light`: a small, fixed check per write that does not depend on the configuration of the project.

A write goes through exactly these steps (the gate does the first one, this module the others):

1. syntax and structure (the built-in `ast` check of the gate);
2. `ruff check --isolated --select <UNIVERSAL_RULES + SECURITY_RULES>` with the ruff of the **server** (`sys.executable -m ruff`): no configuration file of the project is read,
   no environment of the project is needed; the syntax is checked against the lowest Python version of the project (`target_version`);
3. comparison with the text before: only findings the old text did not have block the write (same rule and message, position ignored, see `new_findings`).

`ADVISORY_RULES` are reported ("Advice") and never block. Nothing else runs on a write: no formatter, no fix, no other linter, no type checker, no check of dependent files.
The text that is written is the text that was submitted.

A ruff that cannot run (not installed, crashed, timed out) blocks the write with the reason (fail closed).

The rule lists are constants of this module and nowhere else.
"""

from __future__ import annotations

import ast
import configparser
import functools
import importlib.metadata
import json
import re
import sys
import tomllib
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final

from fachwerk_mcp.code import tool_run
from fachwerk_mcp.code.abort import ABANDONED, CallCancelledError
from fachwerk_mcp.code.findings import Finding, new_findings, short_message

if TYPE_CHECKING:
    from pathlib import Path

LIGHT: Final = "light"
#: ruff rules that block a write when the new text has a finding the old one did not (comma separated, as `--select` takes them)
UNIVERSAL_RULES: Final = "E9,F524,F601,F631,F632,F701,F706,F901,PLE0101"
#: ruff rules that are only reported (comma separated; empty: none)
ADVISORY_RULES: Final = "F821,F822,F823,F401,F841,F811,B006,B015,E722"
#: ruff security rules (flake8-bandit) that block a write when the new text has a finding the old one did not; they are not applied to test files.
#: Only patterns that are unsafe on their own: a rule that fires on harmless code is advice (`SECURITY_ADVICE`)
SECURITY_RULES: Final = (
    "S102,S202,S301,S302,S306,S307,S313,S314,S315,S316,S317,S318,S319,S323,"
    "S501,S502,S503,S504,S506,S507,S508,S509,S602,S604,S605,S701"
)
#: security rules that are only reported (not applied to test files)
SECURITY_ADVICE: Final = "S103,S104,S105,S106,S107,S108,S113,S308,S310,S311,S324,S608"
#: rules that report a call as `seems safe` (a literal command): shown as advice, not blocking
SHELL_RULES: Final = frozenset({"S602", "S604", "S605"})
SEEMS_SAFE: Final = "seems safe"
#: the safe alternative and the way out for each blocking security rule (appended to the message)
SAFE_ALTERNATIVE: Final = {
    "S102": "Do not execute strings; call a function or dispatch through a dict.",
    "S307": "Use `ast.literal_eval` for literals, otherwise parse the input explicitly.",
    "S301": "Load untrusted data with `json` (or another data-only format), not `pickle`.",
    "S302": "Load untrusted data with `json`, not `marshal`.",
    "S306": "Use `tempfile.mkstemp()`, `NamedTemporaryFile()` or `TemporaryDirectory()`.",
    "S202": 'Pass `filter="data"` to `extractall`/`extract` (Python 3.12+) or check each member.',
    "S323": "Use `ssl.create_default_context()`, which verifies certificates.",
    "S501": "Verify certificates; give `verify=` the path of the CA file if a private CA is used.",
    "S502": "Use `ssl.create_default_context()` with TLS 1.2 or newer.",
    "S503": "Use `ssl.create_default_context()` with TLS 1.2 or newer.",
    "S504": "Use `ssl.create_default_context()` with TLS 1.2 or newer.",
    "S506": "Use `yaml.safe_load` or `Loader=yaml.SafeLoader`.",
    "S507": "Load the known host keys and use `RejectPolicy` instead of an auto-add policy.",
    "S508": "Use SNMP v3 with authentication and privacy.",
    "S509": "Use SNMP v3 with authentication and privacy.",
    "S602": 'Pass the command as a list (`subprocess.run(["ls", name])`) without `shell=True`.',
    "S604": "Pass the command as a list without `shell=True`.",
    "S605": "Use `subprocess.run([...])` with a list instead of a shell command.",
    "S701": "Use `autoescape=True` or `select_autoescape()`.",
}
XML_ALTERNATIVE: Final = "Parse untrusted XML with `defusedxml`."
NOSEC: Final = re.compile(r"#\s*nosec\b", re.IGNORECASE)
#: the Python versions ruff accepts as a target (the target is clamped into this range)
OLDEST_TARGET: Final = (3, 7)
NEWEST_TARGET: Final = (3, 15)
REQUIRES_PYTHON: Final = "requires-python"
PYTHON_REQUIRES: Final = "python_requires"
SERVER_PYTHON: Final = "Python of the server"
_BOUND: Final = re.compile(r"^(>=|>|~=|==)\s*(\d+)(?:\.(\d+))?")
#: what the profile does not check (shown by `gate show` and `fachwerk` with the topic `info`)
NOT_CHECKED: Final = (
    "format, import order, style and design rules, type checks, the files that use a changed name"
)
SECONDS: Final = 30.0
MESSAGE_LIMIT: Final = 300
NAME_CODES: Final = frozenset({"F821", "F822", "F823"})
SYNTAX_CODE: Final = "invalid-syntax"


@dataclass(frozen=True)
class Target:
    """The Python version the syntax is checked against and where it comes from."""

    version: tuple[int, int]
    origin: str

    @property
    def ruff(self) -> str:
        """Return the value of `--target-version` of ruff (`py39`)."""
        return f"py{self.version[0]}{self.version[1]}"

    def __str__(self) -> str:
        """Return `Python 3.9 (requires-python)`."""
        return f"Python {self.version[0]}.{self.version[1]} ({self.origin})"


def _lower_bound(spec: str) -> tuple[int, int] | None:
    """Return the lowest version a `requires-python` value allows (None: no lower bound or not readable)."""
    found: list[tuple[int, int]] = []
    for part in spec.split(","):
        match = _BOUND.match(part.strip())
        if match is None:
            continue
        major, minor = int(match.group(2)), int(match.group(3) or 0)
        found.append((major, minor + 1 if match.group(1) == ">" else minor))
    return max(found) if found else None


def server_python() -> tuple[int, int]:
    """Return the version of the Python this server runs with."""
    return (sys.version_info.major, sys.version_info.minor)


def _pyproject_spec(root: Path) -> str:
    """Return `requires-python` of the `pyproject.toml` in the project root (empty: none)."""
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        spec = data.get("project", {}).get("requires-python")
    except (OSError, ValueError, AttributeError):
        return ""
    return spec if isinstance(spec, str) else ""


def _setup_cfg_spec(root: Path) -> str:
    """Return `python_requires` of `[options]` in `setup.cfg` (empty: none)."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string((root / "setup.cfg").read_text(encoding="utf-8"))
        return parser.get("options", "python_requires", fallback="").strip()
    except (OSError, configparser.Error):
        return ""


def _setup_py_spec(root: Path) -> str:
    """Return the text constant `python_requires=...` of a call in `setup.py`, read from the syntax tree (the file is never run; empty: none or not a constant)."""
    try:
        tree = ast.parse((root / "setup.py").read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return ""
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "python_requires":
            value = node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return value.value
    return ""


def target_version(root: Path) -> Target:
    """Return the oldest Python version the project supports: the lower bound of `requires-python` (`pyproject.toml`), else `python_requires` (`setup.cfg`, then `setup.py`), else the Python of the server (never the project interpreter)."""
    sources = (
        (REQUIRES_PYTHON, _pyproject_spec),
        (PYTHON_REQUIRES + " (setup.cfg)", _setup_cfg_spec),
        (PYTHON_REQUIRES + " (setup.py)", _setup_py_spec),
    )
    for origin, read in sources:
        bound = _lower_bound(read(root))
        if bound is not None:
            return Target(max(OLDEST_TARGET, min(NEWEST_TARGET, bound)), origin)
    return Target(
        max(OLDEST_TARGET, min(NEWEST_TARGET, server_python())), SERVER_PYTHON
    )


@functools.lru_cache(maxsize=1)
def ruff_version() -> str:
    """Return the version of the ruff of the server (`unknown` when it cannot be told)."""
    try:
        return importlib.metadata.version("ruff")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _rules(value: str) -> tuple[str, ...]:
    """Return a comma separated list of rules as a tuple."""
    return tuple(part.strip() for part in value.split(",") if part.strip())


def describe(root: Path | None = None) -> list[str]:
    """Return what the profile checks and what it does not, as lines (for `gate show` and `fachwerk` with the topic `info`); with the project root, also the target version."""
    target_text = (
        f"{target_version(root)}"
        if root is not None
        else "the oldest supported Python of the project"
    )
    security = f"{SECURITY_RULES} (not in test files)"
    first = (
        f"- every write: syntax and structure; ruff {ruff_version()} (`--isolated`, target version {target_text}, the ruff of the server, no project configuration) "
        f"with the rules {UNIVERSAL_RULES}; only findings the old text did not have block the write"
    )
    lines = [
        first,
        f"- security (same run, same rules of ruff, `# noqa: S...` or `# nosec` on the line accepts a finding): blocking {security}; advice {SECURITY_ADVICE}",
    ]
    if ADVISORY_RULES:
        lines.append(f"- advice only (never blocks): {ADVISORY_RULES}")
    lines.append(f"- not checked: {NOT_CHECKED}")
    return lines


def is_test_file(rel: str) -> bool:
    """Tell whether a file is a test (the security rules are not applied there: tests pickle, parse XML and use fixed passwords on purpose)."""
    parts = rel.replace("\\", "/").split("/")
    name = parts[-1]
    return (
        "tests" in parts[:-1]
        or "test" in parts[:-1]
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


def argv(target: Target, rel: str = "") -> list[str]:
    """Return the command line of the check: the ruff of the server without any configuration, the text on the standard input."""
    parts = [UNIVERSAL_RULES, ADVISORY_RULES]
    if not is_test_file(rel):
        parts += [SECURITY_RULES, SECURITY_ADVICE]
    select = ",".join(part for part in parts if part)
    return [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--isolated",
        "--select",
        select,
        "--target-version",
        target.ruff,
        "--no-cache",
        "--quiet",
        "--output-format=json",
        "--stdin-filename",
        "{rel}",
        "-",
    ]


def level_of(code: str) -> str:
    """Return the class of a finding: syntax errors and undefined names have their own, the rest is a rule of the profile (a new one blocks)."""
    if code == SYNTAX_CODE or code.startswith("E9"):
        return "syntax"
    if code.startswith("S"):
        return "security"
    return "name" if code in NAME_CODES else "chain"


@functools.lru_cache(maxsize=1)
def _blocking_security() -> tuple[str, ...]:
    """Return the blocking security rules as a tuple."""
    return _rules(SECURITY_RULES)


@dataclass
class Run:
    """What one run of ruff gave: the findings, or why it could not check (`crashed`: it is installed, it failed)."""

    findings: list[Finding] = field(default_factory=list)
    error: str = ""
    crashed: bool = False


def run_ruff(root: Path, rel: str, text: str) -> Run:
    """Run ruff on a text (it is not written anywhere); `CallCancelledError` when the call was abandoned meanwhile."""
    target = target_version(root)
    command = [rel if part == "{rel}" else part for part in argv(target, rel)]
    done = tool_run.run(
        command, root, text=text, seconds=SECONDS, python=sys.executable
    )
    if done.error == tool_run.CANCELLED:
        raise CallCancelledError(ABANDONED)
    if done.error == tool_run.TIMEOUT:
        return Run(
            error=f"stopped after {done.seconds:.0f} s (time limit {SECONDS:.0f} s)"
        )
    if done.error:
        return Run(error=done.error)
    if "No module named ruff" in done.stderr:
        return Run(error=f"ruff is not installed in {sys.executable}")
    data = _parse(done.stdout)
    if data is None or done.returncode not in {0, 1}:
        crash = _crash_reason(done)
        if crash:
            return Run(error=crash, crashed=True)
        shown = done.tail() or done.stdout[:200] or "no output"
        return Run(error=f"exit status {done.returncode}: {shown}")
    lines = text.splitlines()
    findings = [
        found
        for item in data or []
        if (found := _finding(item, target)) is not None and not _accepted(found, lines)
    ]
    return Run(findings=findings)


def _parse(stdout: str) -> list[object] | None:
    """Return the JSON list of ruff (a clean run prints `[]`; no output or something else is no result: None)."""
    try:
        data = json.loads(stdout) if stdout.strip() else None
    except ValueError:
        return None
    return data if isinstance(data, list) else None


def _crash_reason(done: tool_run.RunResult) -> str:
    """Return the last line of the traceback of a crashed run (empty when it did not crash)."""
    if done.returncode == 0 or "Traceback (most recent call last)" not in done.stderr:
        return ""
    lines = [line.strip() for line in done.stderr.splitlines() if line.strip()]
    return " ".join(lines[-1].split())[:200] if lines else "unknown error"


def _accepted(found: Finding, lines: list[str]) -> bool:
    """Tell whether a security finding is accepted by a `# nosec` comment on its line (a `# noqa: S...` is handled by ruff itself)."""
    if not found.code.startswith("S") or not 0 < found.line <= len(lines):
        return False
    return NOSEC.search(lines[found.line - 1]) is not None


def _finding(item: object, target: Target) -> Finding | None:
    """Return one entry of the JSON of ruff as a finding (None for an entry that is not one)."""
    if not isinstance(item, dict):
        return None
    place = item.get("location")
    where = place if isinstance(place, dict) else {}
    code = str(item.get("code") or SYNTAX_CODE)
    message = short_message(str(item.get("message", "")), MESSAGE_LIMIT)
    level = level_of(code)
    if code in SHELL_RULES and SEEMS_SAFE in message:
        level = "advice"
    if code == SYNTAX_CODE:
        message += f" [syntax checked against {target}]"
    elif code in _blocking_security() and level != "advice":
        alternative = SAFE_ALTERNATIVE.get(code, XML_ALTERNATIVE)
        message += f" Safe alternative: {alternative} If the risk is accepted, add `# noqa: {code}` to the line."
    return Finding(
        int(where.get("row", 1)),
        code,
        message,
        level,
        int(where.get("column", 0)),
        "ruff",
        "error",
    )


@dataclass
class LightResult:
    """The outcome for one text: new findings that block, advice, how many findings the old text already had, and why ruff could not check (empty: it did)."""

    blocking: list[Finding] = field(default_factory=list)
    advice: list[Finding] = field(default_factory=list)
    legacy: int = 0
    error: str = ""
    crashed: bool = False


def check(root: Path, rel: str, before: str, after: str) -> LightResult:
    """Run the universal rules on the new text and compare with the old one: only findings the old text did not have are new.

    The old text is linted only when the new one has findings (the common case costs one run); with `before == after` or no old text everything counts as new.
    """
    now = run_ruff(root, rel, after)
    if now.error:
        return LightResult(error=now.error, crashed=now.crashed)
    blocking_rules = _rules(UNIVERSAL_RULES)
    blocking_rules = (*blocking_rules, *_blocking_security())
    hard = [
        f
        for f in now.findings
        if f.level != "advice"
        and (f.code == SYNTAX_CODE or f.code.startswith(blocking_rules))
    ]
    soft = [f for f in now.findings if f not in hard]
    old: list[Finding] = []
    if before and before != after and now.findings:
        earlier = run_ruff(root, rel, before)
        if earlier.error:
            return LightResult(error=earlier.error, crashed=earlier.crashed)
        old = earlier.findings
    fresh = new_findings(now.findings, old)
    return LightResult(
        blocking=[f for f in hard if f in fresh],
        advice=[replace(f, level="advice") for f in soft if f in fresh],
        legacy=len(now.findings) - len(fresh),
    )


def failure_text(error: str, *, crashed: bool) -> str:
    """Return the sentence for a ruff that could not check (the write is blocked by it)."""
    if crashed:
        what = f"crashed: {error} (the tool failed; it is installed)"
    else:
        what = f"is part of the profile {LIGHT} but not available: {error}"
    return f"ruff {what}; this write was NOT checked by it."


def checks_line(result: LightResult) -> str:
    """Return the one line of the report: `Checks: syntax ok; universal lint: 0 new findings (ruff 0.17.6)`."""
    count = len(result.blocking) + len(result.advice)
    advice = f", {len(result.advice)} advice" if result.advice else ""
    return f"Checks: syntax ok; universal lint: {count - len(result.advice)} new findings{advice} (ruff {ruff_version()})"
