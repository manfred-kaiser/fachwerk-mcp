# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What is in force for a project, where each value comes from, and what is still open.

The source of a value is `default` (the server's own value), `detected` (found in the files of the project), `pyproject` (the table `[tool.fachwerk-mcp]`, read only) or
`user` (the settings file of the project or the global configuration file). Where detection is not unambiguous the server does not pick silently: it lists an **open
question** with the candidates and the evidence, and it names the assumption it works with. Only files are read; nothing of the project is run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from fachwerk_mcp.code import env, project_settings, recommended
from fachwerk_mcp.code.toolbox.helpers import test_command
from fachwerk_mcp.projectconfig import keys, store

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fachwerk_mcp.storage.dirs import Dirs

RUNNER_COMMANDS: Final = {
    "pytest": "pytest",
    "unittest": "python -m unittest",
    "django": "python manage.py test",
}
#: files that name the way tests are run besides the configuration of the runner
CI_FILES: Final = ("tox.ini", "Makefile", "noxfile.py", "pyproject.toml", "setup.cfg")
UNITTEST_USE: Final = re.compile(r"-m\s+unittest|unittest\s+discover")
PYTEST_FILES: Final = ("pytest.ini", "conftest.py", "tests/conftest.py")
PYTEST_TABLES: Final = ("[tool.pytest", "[tool:pytest]", "[pytest]")
MAX_READ: Final = 200_000
ASSUMED_NOT_APPLIED: Final = "not applied"
#: how many candidates make an open question
SEVERAL: Final = 2
#: folders next to the packages that are not source roots
NOT_SOURCE: Final = frozenset(
    {"tests", "test", "docs", "doc", "scripts", "examples", "build", "dist", "venv"},
)


@dataclass(frozen=True)
class Setting:
    """One setting in force: its value as text, where it comes from and a note."""

    name: str
    value: str
    source: str
    note: str = ""


@dataclass(frozen=True)
class OpenQuestion:
    """A setting the server cannot settle alone: what it assumed, the candidates and what points to each."""

    key: str
    assumed: str
    candidates: tuple[str, ...]
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    """The effective settings of a project and its open questions."""

    settings: tuple[Setting, ...]
    questions: tuple[OpenQuestion, ...]
    problems: tuple[str, ...] = ()

    def value_of(self, name: str) -> Setting | None:
        """Return the setting of a key."""
        return next((s for s in self.settings if s.name == name), None)


def shown(value: object) -> str:
    """Return a value as it is shown."""
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) or "(none)"
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value) if value not in ("", None) else "(none)"


def _read(path: Path) -> str:
    """Return the start of a text file, or an empty string."""
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            return stream.read(MAX_READ)
    except OSError:
        return ""


def environments(root: Path) -> list[str]:
    """Return the interpreters of the environments in the project (and the two folders above it), in the order the server tries them."""
    found: list[str] = []
    for folder in (root, *root.parents[:2]):
        for name in env.IN_PROJECT_NAMES:
            interpreter = env.interpreter_in(folder / name)
            if interpreter and interpreter not in found:
                found.append(interpreter)
    return found


def test_runners(root: Path) -> dict[str, list[str]]:
    """Return the test runners the files of the project point to, each with the evidence."""
    found: dict[str, list[str]] = {}
    for name in PYTEST_FILES:
        if (root / name).is_file():
            found.setdefault("pytest", []).append(name)
    for name in CI_FILES:
        text = _read(root / name)
        if any(table in text for table in PYTEST_TABLES):
            found.setdefault("pytest", []).append(f"{name} configures pytest")
        if UNITTEST_USE.search(text):
            found.setdefault("unittest", []).append(f"{name} runs unittest")
    workflows = root / ".github" / "workflows"
    if workflows.is_dir():
        for path in sorted(workflows.glob("*.y*ml"))[:10]:
            if UNITTEST_USE.search(_read(path)):
                found.setdefault("unittest", []).append(f"{path.name} runs unittest")
    if (root / "manage.py").is_file():
        found.setdefault("django", []).append("manage.py")
    return found


def source_candidates(root: Path) -> dict[str, list[str]]:
    """Return the folders that could be the source root, each with the packages in it: `src` and the project folder itself (`.`)."""
    found: dict[str, list[str]] = {}
    for label, folder in (("src", root / "src"), (".", root)):
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            continue
        names = [
            e.name
            for e in entries
            if e.is_dir()
            and (e / "__init__.py").is_file()
            and e.name not in NOT_SOURCE
            and not e.name.startswith((".", "_"))
        ]
        if names:
            found[label] = names[:6]
    return found


def _python_setting(
    root: Path,
    user: project_settings.ProjectSettings,
) -> tuple[Setting, OpenQuestion | None]:
    """Return the interpreter setting and the question when the project has several environments."""
    if user.python:
        note = "" if Path(user.python).is_file() else "no such file, so it is ignored"
        return Setting("python", user.python, store.USER, note), None
    chosen = env.find_environment(root)
    setting = Setting(
        "python",
        chosen.python,
        store.DETECTED if chosen.found else store.DEFAULT,
        env.KIND_NAMES.get(chosen.kind, chosen.kind),
    )
    found = environments(root)
    if len(found) < SEVERAL:
        return setting, None
    evidence = tuple(f"environment found: {path}" for path in found)
    return setting, OpenQuestion("python", chosen.python, tuple(found), evidence)


def _source_setting(
    root: Path,
    layers: store.Layers,
) -> tuple[Setting, OpenQuestion | None]:
    """Return the source roots setting and the question when both `src` and the project folder hold packages."""
    for source, values in (
        (store.USER, layers.user),
        (store.PYPROJECT, layers.pyproject),
    ):
        if "source_roots" in values:
            return Setting("source_roots", shown(values["source_roots"]), source), None
    detected = list(recommended.detect_facts(root).source_roots)
    if detected:
        setting = Setting("source_roots", shown(detected), store.DETECTED)
    else:
        setting = Setting("source_roots", "(the project folder)", store.DEFAULT)
    candidates = source_candidates(root)
    if len(candidates) < SEVERAL:
        return setting, None
    evidence = tuple(
        f"{label}: packages {', '.join(names)}" for label, names in candidates.items()
    )
    return setting, OpenQuestion(
        "source_roots",
        setting.value,
        tuple(candidates),
        evidence,
    )


def _test_settings(
    root: Path,
    layers: store.Layers,
) -> tuple[list[Setting], OpenQuestion | None]:
    """Return the test runner and test command settings and the question when the files name several runners."""
    runner = str(layers.user.get("test_runner", ""))
    command = str(layers.user.get("test_command", ""))
    detected = test_command(root)
    if command:
        shown_command = Setting("test_command", command, store.USER)
    elif runner:
        shown_command = Setting(
            "test_command",
            RUNNER_COMMANDS[runner],
            store.USER,
            "of the runner",
        )
    else:
        shown_command = Setting(
            "test_command",
            shown(detected),
            store.DETECTED if detected else store.DEFAULT,
        )
    if runner:
        shown_runner = Setting("test_runner", runner, store.USER)
    elif detected:
        name = "django" if "manage.py" in detected else "pytest"
        shown_runner = Setting("test_runner", name, store.DETECTED)
    else:
        shown_runner = Setting("test_runner", "(none)", store.DEFAULT)
    runners = test_runners(root)
    if len(runners) < SEVERAL or runner or command:
        return [shown_runner, shown_command], None
    assumed = f"{shown_runner.value} ({shown_command.value})"
    evidence = tuple(item for items in runners.values() for item in items)
    question = OpenQuestion("test_runner", assumed, tuple(runners), evidence)
    return [shown_runner, shown_command], question


def _layered(
    name: str,
    layers: store.Layers,
    *,
    default: object,
    user_value: object = None,
) -> Setting:
    """Return a setting that the user or the project can set, else the default."""
    if name in layers.user:
        return Setting(name, shown(layers.user[name]), store.USER)
    if user_value:
        return Setting(name, shown(user_value), store.USER)
    if name in layers.pyproject:
        return Setting(name, shown(layers.pyproject[name]), store.PYPROJECT)
    return Setting(name, shown(default), store.DEFAULT)


def compute(root: Path, dirs: Dirs) -> Report:
    """Return the effective settings of a project with their sources and the open questions."""
    layers = store.layers(root, dirs)
    user = project_settings.load(root, dirs.config_file, dirs.project_config(root))
    table = store.gate_table(dirs, user.code_gate)
    gate = project_settings.GateSettings.from_table(table)
    python, python_question = _python_setting(root, user)
    sources, source_question = _source_setting(root, layers)
    tests, test_question = _test_settings(root, layers)
    confirmed = "" if gate.chosen else "; not confirmed by the user yet"
    settings = [
        python,
        sources,
        *tests,
        _layered("ignore", layers, default=[], user_value=list(user.ignore)),
        _layered("protected", layers, default=[]),
        _layered("language_server", layers, default=True),
        Setting(
            "gate_mode",
            gate.mode,
            store.USER if "mode" in table else store.DEFAULT,
        ),
        Setting(
            "gate_profile",
            gate.profile,
            store.USER if "profile" in table else store.DEFAULT,
            f"only the user sets it{confirmed}",
        ),
    ]
    questions = [q for q in (python_question, source_question, test_question) if q]
    why = "the project asks for it in [tool.fachwerk-mcp]; it can start a program or check less, so only the user can confirm it"
    questions.extend(
        OpenQuestion(name, ASSUMED_NOT_APPLIED, (shown(value),), (why,))
        for name, value in layers.requests.items()
        if name not in layers.user
    )
    return Report(tuple(settings), tuple(questions), layers.problems)


def assumptions(report: Report, names: Sequence[str]) -> list[str]:
    """Return one sentence per open question of the given keys: what the server assumed instead of an answer."""
    return [
        f"Assumed {q.key}: {q.assumed}; open question, candidates: {', '.join(q.candidates)} (config_get lists them, the user decides through config_propose)."
        for q in report.questions
        if q.key in names and q.assumed != ASSUMED_NOT_APPLIED
    ]


def _setting_line(setting: Setting) -> str:
    """Return the line of one setting."""
    note = f" [{setting.note}]" if setting.note else ""
    spec = keys.SPECS.get(setting.name)
    unused = (
        " [recorded, the checks do not use it yet]" if spec and not spec.used else ""
    )
    return f"  {setting.name}: {setting.value} ({setting.source}){note}{unused}"


def render(name: str, report: Report) -> str:
    """Return the report as text for the model."""
    lines = [f"Settings of project {name} (value, source):"]
    lines.extend(_setting_line(setting) for setting in report.settings)
    lines.extend(f"  problem: {p}" for p in report.problems)
    if not report.questions:
        lines.append("Open questions: none.")
        return "\n".join(lines)
    lines.append(
        "Open questions (the server did not decide; ask the user, then config_propose):",
    )
    for number, question in enumerate(report.questions, 1):
        lines.append(f"  {number}. {question.key}: assumed {question.assumed}")
        lines.append(f"     candidates: {', '.join(question.candidates)}")
        lines.extend(f"     evidence: {item}" for item in question.evidence)
    return "\n".join(lines)


@dataclass(frozen=True)
class Applied:
    """What the server acts on from the settings of a project, besides what `ProjectSettings` holds: the user's values first, the project's `[tool.fachwerk-mcp]` below."""

    ignore: tuple[str, ...] = ()
    protected: tuple[str, ...] = ()
    #: the test command the user set (or the command of the runner the user chose); empty: detected
    test_command: str = ""
    language_server: bool = True

    @property
    def fingerprint(self) -> str:
        """A text that changes when one of the values changes (the toolbox of a project is built again then)."""
        return repr(
            (self.ignore, self.protected, self.test_command, self.language_server),
        )


def applied(layers: store.Layers, user: project_settings.ProjectSettings) -> Applied:
    """Return the values the server acts on: the user's, else those of `[tool.fachwerk-mcp]` (only the keys it may set)."""
    from_project = layers.pyproject.get("ignore", [])
    ignore = user.ignore or (
        tuple(from_project) if isinstance(from_project, list) else ()
    )
    protected = layers.user.get("protected", layers.pyproject.get("protected", []))
    runner = str(layers.user.get("test_runner", ""))
    command = str(layers.user.get("test_command", "")) or RUNNER_COMMANDS.get(
        runner,
        "",
    )
    return Applied(
        tuple(ignore),
        tuple(protected) if isinstance(protected, list) else (),
        command,
        layers.user.get("language_server") is not False,
    )
