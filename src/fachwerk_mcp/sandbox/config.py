# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What the sandbox of the commands sees besides the project folder: the `[sandbox]` table of the configuration.

    [sandbox]
    enabled = true                       # the sandbox is on by default; commands are refused when it is off
    paths_ro = ["~/tools/data"]          # extra folders (or files) the commands can read
    paths_rw = []                        # extra folders the commands can also write (default empty, only set here)
    programs = ["~/tools/bin/tool"]      # programs outside the project that commands may run (with their environment, read only)
    protect_git = true                   # the .git folder of the project is read only for commands (no planted hooks or config)

Default: everything empty, the sandbox sees the project folder only. The configuration is a parameter: a TOML file
(`load(path)`) or the already parsed mapping (`load(mapping)`); nothing here looks up where it lives.

Every entry is checked when it is stored and again each time a sandbox is built: an absolute path (after `~`), no `..`, no link as last part,
existing, not `/`, not the home folder or a folder above it, nothing that holds or lies in a secret place (`.ssh`, `.gnupg`, cloud credentials,
the places the caller names in `protected`, for example the folders of this server). An entry that fails later (the folder is gone) is skipped,
never an error of the whole sandbox. Standard library only.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: places below the home folder that hold secrets: never an extra folder, nothing below them, and the sandbox hides the home folder anyway
SECRET_HOME_PATHS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".docker",
    ".netrc",
    ".config/gh",
    ".config/glab-cli",
    ".config/git",
    ".config/gcloud",
    ".config/autostart",
    ".local/share/keyrings",
    ".mozilla",
    ".config/chromium",
    ".config/google-chrome",
    ".password-store",
    ".bash_history",
    ".bashrc",
    ".profile",
    ".zshrc",
)
KEYS = ("paths_ro", "paths_rw", "programs")
#: the switches of the table (booleans)
FLAGS = ("enabled", "protect_git")
MAX_ENTRIES = 20
MAX_LENGTH = 300
#: more places that hold secrets (below the home folder): the folders of this server and the credentials of other coding tools
EXTRA_SECRET_PATHS = (
    ".config/fachwerk-mcp",
    ".local/state/fachwerk-mcp",
    ".local/share/fachwerk-mcp",
    ".config/opencode",
    ".local/share/opencode",
    ".claude",
    ".claude.json",
    ".gnupg",
)
#: the places the sandbox hides from commands: the home folder is empty, `/tmp` and `/run` are fresh
MASKED_ROOTS = (
    "/tmp",  # noqa: S108  # nosec B108 - a path the sandbox mounts over, no temporary file is made
    "/run",
)
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class SandboxPaths:
    """The three lists as stored (with `~` as the user wrote it) and the switch of the sandbox (`enabled`, on by default)."""

    paths_ro: list[str] = field(default_factory=list)
    paths_rw: list[str] = field(default_factory=list)
    programs: list[str] = field(default_factory=list)
    stored: bool = False
    enabled: bool = True
    protect_git: bool = True

    def to_dict(self) -> dict[str, object]:
        """Return the values as JSON data."""
        data: dict[str, object] = {key: list(getattr(self, key)) for key in KEYS}
        data["enabled"] = self.enabled
        data["protect_git"] = self.protect_git
        return data

    def empty(self) -> bool:
        """Tell whether nothing is added (the default: the sandbox sees the project folder only)."""
        return not (self.paths_ro or self.paths_rw or self.programs)


@dataclass(frozen=True)
class Resolved:
    """The usable entries as real paths (what the sandbox arguments are built from)."""

    ro: tuple[Path, ...] = ()
    rw: tuple[Path, ...] = ()
    program_folders: tuple[Path, ...] = ()
    programs: tuple[Path, ...] = ()
    skipped: tuple[str, ...] = field(default=())


def home_folder(home: Path | None = None) -> Path:
    """Return the home folder (real path)."""
    return (home if home is not None else Path.home()).resolve()


def secret_places(
    home: Path | None = None,
    protected: Sequence[Path] = (),
) -> tuple[Path, ...]:
    """Return the real paths that hold secrets: `SECRET_HOME_PATHS`, a few more below the home folder, and the `protected` places the caller names."""
    base = home_folder(home)
    names = dict.fromkeys((*SECRET_HOME_PATHS, *EXTRA_SECRET_PATHS))
    places = [Path(os.path.realpath(base / name)) for name in names]
    places.extend(Path(os.path.realpath(place)) for place in protected)
    return tuple(dict.fromkeys(places))


def expand(raw: str, home: Path | None = None) -> Path:
    """Return the path with a leading `~` replaced by the home folder (no resolving)."""
    base = home_folder(home)
    if raw == "~":
        return base
    if raw.startswith("~/"):
        return base / raw[2:]
    return Path(raw)


def _secret_reason(real: Path, home: Path | None, protected: Sequence[Path]) -> str:
    """Return why a real path holds or lies in a secret place (a sentence), or an empty string."""
    for place in secret_places(home, protected):
        if real == place or place in real.parents:
            return "Credentials or the configuration of this server are kept there (for example .ssh); that cannot be shared."
        if real in place.parents:
            return "This folder contains a place with credentials (for example .ssh) and cannot be shared."
    return ""


def forbidden_reason(
    real: Path,
    home: Path | None = None,
    protected: Sequence[Path] = (),
) -> str:
    """Return why a real path can never be shown to a sandbox (a sentence), or an empty string."""
    base = home_folder(home)
    if real == Path("/"):
        return 'The root folder "/" cannot be shared.'
    if real == base:
        return "The home folder itself cannot be shared: it holds credentials."
    if real in base.parents:
        return "A folder above the home folder contains the home folder and cannot be shared."
    return _secret_reason(real, home, protected)


def masked(real: Path, home: Path | None = None) -> bool:
    """Tell whether the sandbox hides this real path from commands (inside the home folder, `/tmp` or `/run`)."""
    base = home_folder(home)
    if real == base or base in real.parents:
        return True
    return any(
        real == Path(root) or Path(root) in real.parents for root in MASKED_ROOTS
    )


def _form_problem(raw: object) -> tuple[str, str]:
    """Return the entry as text and a problem with its form (empty, too long, control character, not absolute, `..`)."""
    if not isinstance(raw, str) or not raw.strip():
        return "", "An entry is empty."
    text = raw.strip()
    if len(text) > MAX_LENGTH or CONTROL.search(raw):
        return "", "An entry is too long or contains a control character."
    if not (text == "~" or text.startswith(("/", "~/"))):
        return "", f'"{text[:60]}" is not an absolute path (it starts with / or ~/).'
    if ".." in Path(text).parts:
        return "", f'"{text[:60]}" contains "..".'
    return text, ""


def _link_problem(lexical: Path, real: Path, text: str, home: Path | None) -> str:
    """Return the problem with a link: the entry itself is one, or it leads out of the home folder."""
    if lexical.is_symlink():
        return f'"{text[:60]}" is a link; please enter its target instead.'
    base = home_folder(home)
    inside_home = lexical.is_relative_to(base) or lexical.is_relative_to(Path.home())
    if inside_home and not real.is_relative_to(base):
        return f'"{text[:60]}" leads out of the home folder through a link.'
    return ""


def _kind_problem(real: Path, kind: str, text: str) -> str:
    """Return the problem with what the entry is (a program must run, `rw` must be a folder, `ro` a folder or a file)."""
    if kind == "program":
        ok, problem = (
            real.is_file() and os.access(real, os.X_OK),
            "is not an executable program.",
        )
    elif kind == "rw":
        ok, problem = (
            real.is_dir(),
            "is not a folder (only folders can be writable).",
        )
    else:
        ok, problem = real.is_dir() or real.is_file(), "is neither a folder nor a file."
    return "" if ok else f'"{text[:60]}" {problem}'


def check_entry(
    raw: object,
    kind: str,
    home: Path | None = None,
    protected: Sequence[Path] = (),
) -> tuple[Path | None, str]:
    """Check one entry (`kind`: `ro`, `rw` or `program`); return the real path and an empty text, or None and the problem."""
    text, problem = _form_problem(raw)
    lexical = expand(text, home)
    if not problem and not os.path.lexists(lexical):
        problem = f'"{text[:60]}" does not exist.'
    real = Path(os.path.realpath(lexical))
    if (
        not problem and kind != "program"
    ):  # a program may be a link inside its environment
        problem = _link_problem(lexical, real, text, home)
    problem = problem or _kind_problem(real, kind, text)
    for candidate in (
        () if problem else ({lexical, real} if kind != "program" else {real})
    ):
        why = forbidden_reason(candidate, home, protected)
        problem = f'"{text[:60]}": {why}' if why else problem
    return (None, problem) if problem else (real, "")


def _environment_folders(
    program: Path,
    home: Path | None,
    protected: Sequence[Path],
) -> tuple[list[Path], str]:
    """Return the folders a program needs besides itself (read only) and a problem text.

    The folders are its virtual environment (`pyvenv.cfg` one level up) or its own folder, and the base installation named in `pyvenv.cfg`,
    as far as the sandbox hides them. The problem is set when one of them can never be shown.
    """
    folders: list[Path] = []
    for candidate in dict.fromkeys((program, Path(os.path.realpath(program)))):
        parent = candidate.parent
        cfg = parent.parent / "pyvenv.cfg"
        env = parent.parent if cfg.is_file() else parent
        folders.append(env)
        if cfg.is_file():
            try:
                for line in cfg.read_text(
                    encoding="utf-8",
                    errors="replace",
                ).splitlines():
                    key, _, value = line.partition("=")
                    if key.strip() == "home" and value.strip().startswith("/"):
                        folders.append(Path(os.path.realpath(value.strip())).parent)
            except OSError:
                pass
    needed: list[Path] = []
    for folder in dict.fromkeys(folders):
        if not masked(folder, home):
            continue
        why = forbidden_reason(folder, home, protected)
        if why:
            return (
                [],
                f"The environment of the program ({folder}) cannot be shared. {why}",
            )
        needed.append(folder)
    return needed, ""


def program_folders(
    raw: str,
    home: Path | None = None,
    protected: Sequence[Path] = (),
) -> tuple[Path | None, list[Path], str]:
    """Return the program as a path, the folders to show read only (its environment) and a problem text (empty when fine) for one entry of `programs`."""
    real, problem = check_entry(raw, "program", home, protected)
    if real is None:
        return None, [], problem
    lexical = expand(raw.strip(), home)
    folders, why = _environment_folders(lexical, home, protected)
    if why:
        return None, [], f'"{raw.strip()[:60]}": {why}'
    return lexical, folders, ""


def resolve(
    paths: SandboxPaths,
    home: Path | None = None,
    protected: Sequence[Path] = (),
) -> Resolved:
    """Return the entries that are usable now (an entry that fails is skipped and named in `skipped`)."""
    ro: list[Path] = []
    rw: list[Path] = []
    folders: list[Path] = []
    programs: list[Path] = []
    skipped: list[str] = []
    for raw in paths.paths_ro:
        real, problem = check_entry(raw, "ro", home, protected)
        if real is None:
            skipped.append(problem)
        elif masked(real, home):
            ro.append(real)
    for raw in paths.paths_rw:
        real, problem = check_entry(raw, "rw", home, protected)
        if real is None:
            skipped.append(problem)
        else:
            rw.append(
                real,
            )  # also outside the hidden places: the base mount is read only
    for raw in paths.programs:
        program, env, problem = program_folders(raw, home, protected)
        if program is None:
            skipped.append(problem)
            continue
        programs.append(program)
        folders.extend(env)
    return Resolved(
        tuple(dict.fromkeys(ro)),
        tuple(dict.fromkeys(rw)),
        tuple(dict.fromkeys(folders)),
        tuple(dict.fromkeys(programs)),
        tuple(skipped),
    )


def _list(
    data: Mapping[str, object],
    key: str,
    kind: str,
    problems: list[str],
    home: Path | None,
    protected: Sequence[Path],
) -> list[str]:
    value = data.get(key, [])
    if not isinstance(value, list) or len(value) > MAX_ENTRIES:
        problems.append(
            f'"{key}" is a list with at most {MAX_ENTRIES} entries.',
        )
        return []
    items: list[str] = []
    for item in value:
        _, problem = check_entry(item, kind, home, protected)
        if problem:
            problems.append(problem)
        elif isinstance(item, str):
            items.append(item.strip())
    if len(set(items)) != len(items):
        problems.append(f'"{key}" contains an entry twice.')
    return list(dict.fromkeys(items))


def parse_request(
    data: object,
    home: Path | None = None,
    protected: Sequence[Path] = (),
) -> tuple[SandboxPaths, list[str]]:
    """Check a proposed table: every problem is named, an unknown key is refused."""
    problems: list[str] = []
    result = SandboxPaths(stored=True)
    if not isinstance(data, dict):
        return result, ["The sandbox setting is a table."]
    problems += [
        f'"{str(key)[:30]}" is not part of the sandbox setting.'
        for key in data
        if key not in (*KEYS, *FLAGS)
    ]
    result.paths_ro = _list(data, "paths_ro", "ro", problems, home, protected)
    result.paths_rw = _list(data, "paths_rw", "rw", problems, home, protected)
    result.programs = _list(data, "programs", "program", problems, home, protected)
    # a table without the key keeps the sandbox on
    enabled = data.get("enabled", True)
    if isinstance(enabled, bool):
        result.enabled = enabled
    else:
        problems.append('"enabled" is a boolean (true or false).')
    protect_git = data.get("protect_git", True)
    if isinstance(protect_git, bool):
        result.protect_git = protect_git
    else:
        problems.append('"protect_git" is a boolean (true or false).')
    return result, problems


def from_table(table: object) -> tuple[SandboxPaths, list[str]]:
    """Return the stored lists of an already parsed `[sandbox]` table and the problems found.

    A stored entry that does not pass any more (folder removed) is dropped from the use, not from the table.
    """
    if table is None:
        return SandboxPaths(), []
    if not isinstance(table, dict):
        return SandboxPaths(), ["The sandbox setting is a table."]
    stored = SandboxPaths(stored=True)
    problems: list[str] = []
    for key in KEYS:
        value = table.get(key, [])
        if isinstance(value, list):
            setattr(
                stored,
                key,
                [v.strip() for v in value if isinstance(v, str) and v.strip()][
                    :MAX_ENTRIES
                ],
            )
        else:
            problems.append(f'"{key}" is not a list.')
    enabled = table.get("enabled", True)
    if isinstance(enabled, bool):
        stored.enabled = enabled
    else:
        problems.append('"enabled" is not a boolean; the sandbox stays on.')
    protect_git = table.get("protect_git", True)
    if isinstance(protect_git, bool):
        stored.protect_git = protect_git
    else:
        problems.append('"protect_git" is not a boolean; .git stays read only.')
    return stored, problems


def load(
    source: Path | Mapping[str, Any] | None = None,
) -> tuple[SandboxPaths, list[str]]:
    """Return the stored lists and the problems found.

    `source` is a TOML file or the parsed configuration (a mapping with a `sandbox` table); `None`, a missing file or a missing table
    gives the defaults, a damaged file gives the defaults and a problem. Nothing else is read.
    """
    if source is None:
        return SandboxPaths(), []
    if isinstance(source, Path):
        try:
            data: Mapping[str, Any] = tomllib.loads(source.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return SandboxPaths(), []
        except (OSError, ValueError):
            return SandboxPaths(), [
                "The configuration file cannot be read; the defaults apply.",
            ]
    else:
        data = source
    return from_table(data.get("sandbox"))


def with_entry(paths: SandboxPaths, kind: str, raw: str) -> SandboxPaths:
    """Return a copy with one more entry (`kind`: `ro` or `program`). The entry must have passed `check_entry`."""
    result = SandboxPaths(
        list(paths.paths_ro),
        list(paths.paths_rw),
        list(paths.programs),
        stored=True,
        enabled=paths.enabled,
        protect_git=paths.protect_git,
    )
    target = result.programs if kind == "program" else result.paths_ro
    if raw not in target:
        target.append(raw)
    return result
