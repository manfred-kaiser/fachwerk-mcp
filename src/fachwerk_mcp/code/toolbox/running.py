# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# ruff: noqa: FBT001, FBT002
# A boolean parameter of a tool is part of the tool schema, so it stays positional.
"""`run_tests`: run the tests of the project, always inside the sandbox.

The test command never runs on the host. It goes through `fachwerk_mcp.sandbox` (bubblewrap: no network, the home folder empty, only the project folder writable). When the
sandbox cannot start (no `bwrap`, user namespaces forbidden, switched off in the configuration) the tool refuses and says why and what to install or configure.

What the sandbox is told comes from `SandboxSetup` (the `[sandbox]` table, the places that are never shown). It is
a plain attribute `sandbox` of the toolbox; without one the defaults apply (nothing is shared, nothing outside the project is allowed). Two things the sandbox does
not do by itself are done here:

* the files of the project that look like credentials are hidden from the command (`.env` and the like, also in hidden folders), so a test run cannot read what the
  file tools refuse (`fachwerk_mcp.sandbox.credentials`);
* the `.git` folder of the project is read only for the command (`[sandbox] protect_git`).

Everything else is the business of the sandbox package: it shows the interpreter of the project (also below the home folder: uv, pyenv), refuses a program it cannot
show instead of running another one of the same name, and explains a failure that comes from the sandbox.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.code.testing import (
    MAX_TARGETS as MAX_TEST_TARGETS,
)
from fachwerk_mcp.code.testing import (
    affected_tests,
    drop_coverage_report,
    parse_failures,
    render_failures,
    target_of,
)
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    clip,
    command_for_tests,
    is_pytest,
    is_test_path,
    source_packages,
    test_command_is_guessed,
)
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface
from fachwerk_mcp.sandbox import access, bwrap, config, credentials, runner

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: how a target of `run_tests` may look: module, class and test names, paths, nothing a shell or an option could use
TARGET = re.compile(r"[\w./:\[\]-]+")
#: the line of a test run that says how it ended (`OK`, `FAILED (…)`, `==== 3 passed ====`)
VERDICT = re.compile(r"(OK|FAILED|=+ .*(passed|failed|error))")
#: most characters of the answer of `run_tests`
TESTS_LIMIT = 9000
#: most packages whose origin is checked after a pytest run
MAX_CHECKED_PACKAGES = 8
NO_TEST_COMMAND = (
    "The project has no recognizable test command (no pytest setting in pyproject.toml, pytest.ini, setup.cfg or tox.ini, no manage.py, no tests folder). "
    "Propose the setting test_command with config_propose (the user confirms it); then run_tests starts it."
)
GUESSED_NOTE = (
    "Note: the project has a tests folder but no pytest setting, so `{command}` was assumed. "
    "If the project runs its tests differently, propose the setting test_command with config_propose (the user confirms it)."
)
SWITCH_ON = "The user can switch it on again with enabled = true in the [sandbox] table of the configuration."


def default_state(paths: config.SandboxPaths) -> bwrap.SandboxState:
    """Return whether the sandbox can run commands (the real `bwrap`, probed once per process; `paths.enabled` is the switch of the configuration)."""
    return bwrap.probe(enabled=paths.enabled)


@dataclass
class SandboxSetup:
    """What the sandbox of the commands is told: all of it a parameter, nothing looked up.

    `paths` returns the `[sandbox]` lists at each call (a change of the configuration is seen at once), `state` tells whether commands can run, `protected` are
    places that are never shown (the folders of this server), `home` is the home folder to hide (default: the one of the user), `hidden` the names inside the
    project a command must not see (`None`: the files of the project that look like credentials), `limits` the time and output limits (`None`: the defaults of
    the runner) and `environ` the environment of the server (where programs are looked up).
    """

    paths: Callable[[], config.SandboxPaths] = config.SandboxPaths
    state: Callable[[config.SandboxPaths], bwrap.SandboxState] = default_state
    protected: tuple[Path, ...] = ()
    home: Path | None = None
    hidden: tuple[str, ...] | None = None
    limits: bwrap.RunLimits | None = None
    environ: Mapping[str, str] | None = None


def unavailable_text(state: bwrap.SandboxState) -> str:
    """Return the refusal for a sandbox that cannot start: what is wrong and what to install or configure."""
    fix = SWITCH_ON if state.reason == bwrap.DISABLED else bwrap.INSTALL_HINT
    return (
        f"The command was not run. {state.reason or bwrap.NOT_USABLE} "
        f"Commands run only inside the sandbox (bubblewrap: no network, only the project folder writable), never without it. {fix}"
    )


class Running(ToolboxSurface):
    """`run_tests` of the toolbox."""

    #: how the sandbox is set up (`None`: the defaults, created on first use); set it after building the toolbox
    sandbox: SandboxSetup | None = None

    def _sandbox_setup(self) -> SandboxSetup:
        """Return the setup of the sandbox, the defaults when none was given."""
        if self.sandbox is None:
            self.sandbox = SandboxSetup()
        return self.sandbox

    def _credential_files(self) -> tuple[str, ...]:
        """Return the files of the project that look like credentials (the names a command must not see)."""
        return credentials.credential_files(self.root, self.files.is_secret)

    def _in_sandbox(self, command: str) -> str:
        """Run the command in the sandbox and return the answer of the runner; `ToolError` when there is no sandbox (nothing runs) or the command cannot be run."""
        setup = self._sandbox_setup()
        paths = setup.paths()
        state = setup.state(paths)
        if not state.available:
            raise ToolError(unavailable_text(state))
        spec = bwrap.SandboxSpec(
            work_dir=self.root,
            paths=paths,
            home=setup.home,
            hidden=(
                setup.hidden if setup.hidden is not None else self._credential_files()
            ),
            protected=setup.protected,
            protect_git=paths.protect_git,
        )
        gate = access.OutsideGate(
            spec,
            setup.paths,
            python=self.python,
            environ=setup.environ,
        )
        if refusal := gate.check(command):
            return refusal
        try:
            text = runner.run_project_command(
                state,
                spec,
                self.python,
                command,
                setup.limits,
                setup.environ,
                tuple(source_packages(self.root)),
            )
        except (runner.CommandError, bwrap.SandboxUnavailableError) as error:
            raise ToolError(str(error)) from None
        return text

    def _run(self, command: str) -> tuple[str, str]:
        """Run the command; return its answer and a warning (empty when there is none): pytest ran against an installed copy of a package of the project."""
        if self.runner is not None:
            result = self.runner(command)
            warning = ""
        else:
            result = self._in_sandbox(command)
            warning = self._shadow_warning() if is_pytest(command) else ""
        self.version += 1  # a command may have changed files
        return result, warning

    def _shadow_warning(self) -> str:
        """Return a warning when a package of the project is imported from `site-packages` and not from the project's sources (the tests would not see the changes), else an empty string."""
        names = [
            name for names in source_packages(self.root).values() for name in names
        ]
        if not names:
            return ""
        script = "import sys, importlib.util as u; [print(n, getattr(u.find_spec(n), 'origin', None)) for n in sys.argv[1:]]"
        try:
            answer = self._in_sandbox(
                f"python -c {shlex.quote(script)} {' '.join(names[:MAX_CHECKED_PACKAGES])}"
            )
        except ToolError:
            return ""
        shadowed = []
        for line in answer.splitlines():
            name, _, origin = line.partition(" ")
            parts = Path(origin).parts
            if name in names and ("site-packages" in parts or "dist-packages" in parts):
                shadowed.append(name)
        if not shadowed:
            return ""
        return (
            f"Warning: the tests ran against the installed copy of {', '.join(shadowed)}, not the sources in the project folder, "
            "so they do not see the changes made there. Reinstall the package or point the test runner at the sources."
        )

    def _missing_runner(self, command: str) -> str:
        """Return a message when the test runner is not installed next to the project's interpreter, else an empty string.

        A runner found elsewhere on the server's PATH is never used (it would belong to another environment), so say what to install instead of the sandbox's refusal.
        """
        if not is_pytest(command) or not self.python:
            return ""
        folder = Path(self.python).parent
        if not folder.is_dir() or (folder / "pytest").exists():
            return ""
        return (
            f"pytest is not installed in the interpreter of the project ({self.python}). "
            f"Install it there (for example `{self.python} -m pip install pytest`) or point the server at the right interpreter (FACHWERK_MCP_PYTHON). "
            "A pytest from another environment is never used."
        )

    def run_tests(self, target: str = "", changed: bool = False) -> str:
        """Run the tests of the project in the sandbox (all, a module, a class, one test, or only those the changes affect); failures come first with file, line and definition.

        Args:
            target: empty for all; else a module, class or test, for example tests/test_x.py::test_y (pytest) or tests.test_x.Class.test_y (manage.py test)
            changed: only tests that import files changed since the last commit or name their definitions

        """
        command = command_for_tests(self.root, self.test_override)
        if not command:
            return NO_TEST_COMMAND
        if missing := self._missing_runner(command):
            return missing
        targets = target.split()
        if not all(TARGET.fullmatch(item) for item in targets):
            msg = "target may only contain names of modules, classes and tests (letters, digits, . / : _ -). Leave out options and give only the name."
            raise ToolError(msg)
        picked: dict[str, str] = {}
        if changed and not targets:
            moved = self._changed_python()
            picked = affected_tests(
                self.index.files,
                moved,
                self.index.targets,
                is_test_path,
            )
            if not picked:
                return f"No tests affected: {len(moved)} changed Python files, no test imports them or names their definitions. Use target=... or leave out changed to run all tests."
            targets = [
                target_of(rel, dotted=not is_pytest(command))
                for rel in list(picked)[:MAX_TEST_TARGETS]
            ]
        raw, warning = self._run(" ".join([command, *targets]))
        result = drop_coverage_report(raw)
        verdict = next(
            (line for line in reversed(result.splitlines()) if VERDICT.match(line)),
            "",
        )
        head = f"Tests ({command}{' ' + ' '.join(targets) if targets else ''}): {verdict or 'no result recognized'}"
        parts = [head]
        if warning:
            parts.append(warning)
        if not self.test_override and test_command_is_guessed(self.root):
            parts.append(GUESSED_NOTE.format(command=command))
        if picked:
            why = "; ".join(
                f"{rel} ({reason})"
                for rel, reason in list(picked.items())[:MAX_TEST_TARGETS]
            )
            parts.append(f"Affected by the changes: {why}")
        parts.append(
            render_failures(
                parse_failures(result, str(self.root)),
                self.owner_of,
                is_test_path,
            ),
        )
        parts.append(result)
        return clip("\n".join(p for p in parts if p), TESTS_LIMIT)
