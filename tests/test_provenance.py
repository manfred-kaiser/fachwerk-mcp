# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Where the running fachwerk-mcp comes from: an index, a local folder, git, an archive, or no installation."""

from __future__ import annotations

import json
from importlib import metadata
from pathlib import Path

import pytest

import fachwerk_mcp
from fachwerk_mcp import doctor, provenance


class Record(metadata.Distribution):
    """A distribution that holds only the files given."""

    def __init__(self, files: dict[str, str], version: str = "0.3.0") -> None:
        """Hold the text of the files and the version the installation recorded."""
        self.files_by_name = files
        self.recorded_version = version

    def read_text(self, filename: str) -> str | None:
        """Return the text of a file of the record, or `None`."""
        return self.files_by_name.get(filename)

    def locate_file(self, path: str) -> Path:  # type: ignore[override]
        """Return a path in the folder the installation put its files in."""
        return Path("/site") / path

    @property
    def version(self) -> str:
        """Return the version the installation recorded."""
        return self.recorded_version


def origin_of(
    files: dict[str, str],
    *,
    version: str = "0.3.0",
    running: str = "/site/fachwerk_mcp",
) -> provenance.Origin:
    """Return the origin of running code of version 0.3.0 in the folder `running` whose installation holds `files`."""
    return provenance.of_distribution(Record(files, version), running, "0.3.0")


def test_an_installation_without_a_direct_url_came_from_an_index() -> None:
    """No direct URL: a release from a package index, with the installer named."""
    origin = origin_of({"INSTALLER": "uv\n"})
    assert origin.kind == provenance.INDEX
    assert origin.published
    text = origin.describe()
    assert text.startswith("fachwerk-mcp 0.3.0: installed from a package index (PyPI")
    assert "with uv" in text
    assert "files in /site/fachwerk_mcp" in text


def test_an_editable_folder_is_named_and_not_published() -> None:
    """An editable install names the local folder (decoded) and is no release."""
    direct = {
        "url": "file:///home/me/my%20code/fachwerk-mcp",
        "dir_info": {"editable": True},
    }
    origin = origin_of(
        {"direct_url.json": json.dumps(direct), "INSTALLER": "pip"},
        running="/home/me/my code/fachwerk-mcp/src/fachwerk_mcp",
    )
    assert origin.kind == provenance.EDITABLE
    assert not origin.published
    assert origin.source == "/home/me/my code/fachwerk-mcp"
    assert "editable" in origin.describe()


def test_a_local_folder_that_is_not_editable_is_a_copy() -> None:
    """A local folder that was copied in says later changes are not seen."""
    direct = {"url": "file:///src/fachwerk-mcp", "dir_info": {}}
    origin = origin_of({"direct_url.json": json.dumps(direct)})
    assert origin.kind == provenance.LOCAL
    assert "a copy" in origin.describe()


def test_git_names_the_repository_and_the_commit() -> None:
    """A git installation names the repository and the first twelve characters of the commit."""
    direct = {
        "url": "https://example.org/fachwerk-mcp.git",
        "vcs_info": {"vcs": "git", "commit_id": "0123456789abcdef0123"},
    }
    origin = origin_of({"direct_url.json": json.dumps(direct)})
    assert origin.kind == provenance.GIT
    text = origin.describe()
    assert "git+https://example.org/fachwerk-mcp.git at 0123456789ab" in text


def test_an_archive_or_a_local_file_is_not_an_index() -> None:
    """An address or a file that was installed directly is no index release."""
    direct = {"url": "https://example.org/x.tar.gz", "archive_info": {}}
    origin = origin_of({"direct_url.json": json.dumps(direct)})
    assert origin.kind == provenance.ARCHIVE
    wheel = {"url": "file:///tmp/x.whl", "archive_info": {}}
    assert origin_of({"direct_url.json": json.dumps(wheel)}).kind == provenance.LOCAL


@pytest.mark.parametrize("text", ["not json", "[1, 2]", ""])
def test_an_unreadable_record_counts_as_no_record(text: str) -> None:
    """A record that is no JSON object is ignored, so the installation counts as one from an index."""
    assert origin_of({"direct_url.json": text}).kind == provenance.INDEX


def test_code_that_is_not_where_the_installation_put_it_is_no_installation() -> None:
    """A copy of the source folder on the module search path next to an installation of another place is not described by that installation."""
    direct = {"url": "file:///home/me/fachwerk-mcp", "dir_info": {"editable": True}}
    origin = origin_of(
        {"direct_url.json": json.dumps(direct)}, running="/elsewhere/copy/fachwerk_mcp"
    )
    assert origin.kind == provenance.SOURCE
    assert (
        "not installed, run from the source folder /elsewhere/copy/fachwerk_mcp"
        in origin.describe()
    )
    index = origin_of({"INSTALLER": "pip"}, running="/elsewhere/copy/fachwerk_mcp")
    assert index.kind == provenance.SOURCE


def test_a_version_the_installation_recorded_differently_is_said() -> None:
    """An editable install that was not refreshed after a version bump says so."""
    direct = {"url": "file:///src/f", "dir_info": {"editable": True}}
    origin = origin_of(
        {"direct_url.json": json.dumps(direct)},
        version="0.2.0",
        running="/src/f/src/fachwerk_mcp",
    )
    assert origin.recorded == "0.2.0"
    assert "records version 0.2.0" in origin.describe()


def test_without_an_installation_the_source_folder_is_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run from a source folder without an installation: say so, with the folder."""

    def missing(_name: str) -> metadata.Distribution:
        raise metadata.PackageNotFoundError

    monkeypatch.setattr(metadata, "distribution", missing)
    origin = provenance.find()
    assert origin.kind == provenance.SOURCE
    assert origin.version == fachwerk_mcp.__version__
    assert "not installed, run from the source folder" in origin.describe()
    assert "files in" not in origin.describe()


def test_the_running_code_describes_itself() -> None:
    """The real installation yields an origin with the running version."""
    origin = provenance.find()
    assert origin.version == fachwerk_mcp.__version__
    assert origin.describe().startswith(f"fachwerk-mcp {fachwerk_mcp.__version__}: ")


def test_doctor_shows_the_origin_and_only_an_index_is_ok(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The origin is a check of the doctor: ok for a release, a note for anything else."""
    for kind, status in (
        (provenance.INDEX, doctor.OK),
        (provenance.EDITABLE, doctor.NOTE),
    ):
        origin = provenance.Origin("0.3.0", kind, source="/src", files="/f")
        monkeypatch.setattr(provenance, "find", lambda origin=origin: origin)
        checks = doctor.installation()
        assert [c.status for c in checks if origin.describe() == c.text] == [status]
