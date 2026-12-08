# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Where the running fachwerk-mcp comes from: a package index (PyPI), a local folder, git, an archive, or a source folder that was never installed.

A tool that is installed leaves a record of its origin (PEP 610: `direct_url.json` in its `.dist-info` folder, written by pip and uv whenever the installation did not come from an
index), and `INSTALLER` names the program that installed it. Nothing is asked of the network: an installation without a direct URL came from an index, which is PyPI unless the
configuration of pip or uv names another one. `server_info` and `doctor` print the description, so that a user or an agent can see at once whether the published release or something
else is running, and which version.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Final
from urllib.parse import unquote, urlparse

import fachwerk_mcp

DISTRIBUTION: Final = "fachwerk-mcp"
#: where the running code comes from
INDEX: Final = "index"
EDITABLE: Final = "editable"
LOCAL: Final = "local"
GIT: Final = "git"
ARCHIVE: Final = "archive"
SOURCE: Final = "source"


@dataclass(frozen=True)
class Origin:
    """Where the running fachwerk-mcp was installed from."""

    version: str
    kind: str
    #: the folder, the repository or the address it came from (empty for an index)
    source: str = ""
    commit: str = ""
    installer: str = ""
    #: the folder that holds the code that runs
    files: str = ""
    #: the version the installation recorded, when it differs from the running code (an editable install that was not refreshed after a version bump)
    recorded: str = ""

    @property
    def published(self) -> bool:
        """Tell whether the running code is a release from a package index."""
        return self.kind == INDEX

    def describe(self) -> str:
        """Return one sentence: the version, where it was installed from, with what, and where its files are."""
        what = {
            INDEX: "installed from a package index (PyPI, unless pip or uv is set up for another one)",
            EDITABLE: f"installed from the local folder {self.source} (editable: changes there are live)",
            LOCAL: f"installed from {self.source} (a copy: later changes there are not seen)",
            GIT: f"installed from git {self.source}"
            + (f" at {self.commit[:12]}" if self.commit else ""),
            ARCHIVE: f"installed from {self.source}",
            SOURCE: f"not installed, run from the source folder {self.files}",
        }[self.kind]
        parts = [f"fachwerk-mcp {self.version}: {what}"]
        if self.installer and self.kind != SOURCE:
            parts[0] += f" with {self.installer}"
        if self.kind != SOURCE and self.files:
            parts.append(f"files in {self.files}")
        if self.recorded:
            parts.append(
                f"the installation records version {self.recorded}: install it again to refresh that"
            )
        return "; ".join(parts)


def _direct_url(dist: metadata.Distribution) -> dict[str, object]:
    """Return the record of a direct installation (empty for an installation from an index)."""
    try:
        text = dist.read_text("direct_url.json")
        data = json.loads(text) if text else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _path_of(url: str) -> str:
    """Return the path in a `file:` address, or the address itself."""
    parsed = urlparse(url)
    return unquote(parsed.path) if parsed.scheme == "file" else url


def _holds(dist: metadata.Distribution, direct: dict[str, object], files: str) -> bool:
    """Tell whether the code in `files` is the code of the installation `dist`: it lies where the installation put its files, or, for an installation from a local folder, inside that folder (an editable installation points there)."""
    places = []
    with contextlib.suppress(OSError, NotImplementedError):
        places.append(Path(str(dist.locate_file(""))).resolve())
    folder = direct.get("dir_info")
    url = str(direct.get("url", ""))
    if isinstance(folder, dict) and url.startswith("file:"):
        places.append(Path(_path_of(url)).resolve())
    return any(Path(files).resolve().is_relative_to(place) for place in places)


def of_distribution(dist: metadata.Distribution, files: str, version: str) -> Origin:
    """Return the origin of the code that runs (`version`, in the folder `files`) from the record of its installation `dist`; code that is not where that installation put it (a copy of the source folder on the module search path, next to an installation of another place) is not what the installation describes."""
    direct = _direct_url(dist)
    if not _holds(dist, direct, files):
        return Origin(version, SOURCE, files=files)
    installer = (dist.read_text("INSTALLER") or "").strip()
    recorded = dist.version if dist.version != version else ""
    common = {
        "version": version,
        "installer": installer,
        "files": files,
        "recorded": recorded,
    }
    url = str(direct.get("url", ""))
    vcs = direct.get("vcs_info")
    folder = direct.get("dir_info")
    if isinstance(vcs, dict):
        return Origin(
            kind=GIT,
            source=f"{vcs.get('vcs', 'git')}+{url}" if vcs.get("vcs") else url,
            commit=str(vcs.get("commit_id", "")),
            **common,
        )
    if isinstance(folder, dict):
        kind = EDITABLE if folder.get("editable") else LOCAL
        return Origin(kind=kind, source=_path_of(url), **common)
    if direct:
        local = url.startswith("file:")
        return Origin(kind=LOCAL if local else ARCHIVE, source=_path_of(url), **common)
    return Origin(kind=INDEX, **common)


def find() -> Origin:
    """Return where the running fachwerk-mcp comes from."""
    files = str(Path(fachwerk_mcp.__file__).resolve().parent)
    try:
        dist = metadata.distribution(DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return Origin(fachwerk_mcp.__version__, SOURCE, files=files)
    return of_distribution(dist, files, fachwerk_mcp.__version__)
