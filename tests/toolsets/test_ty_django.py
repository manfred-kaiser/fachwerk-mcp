# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""A Django project without django-stubs and without a ty configuration: the server tells ty to read Django as Any, so models and managers raise no false findings."""

from __future__ import annotations

import shutil
import sys
import venv
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from tests.toolsets.support import call, production_server

if TYPE_CHECKING:
    from fachwerk_mcp.storage.dirs import Dirs

TY = shutil.which("ty", path=str(Path(sys.executable).parent))
pytestmark = pytest.mark.skipif(
    TY is None, reason="ty is not installed next to the interpreter"
)

MODEL = """from django.db import models


class Thing(models.Model):
    name = models.CharField(max_length=10)


def first_name() -> str:
    return Thing.objects.filter(name="x").first().name
"""


@pytest.fixture
def django_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """Return a project and the site-packages of its environment, which holds a Django without stubs (a model class without `objects`)."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "manage.py").write_text("", encoding="utf-8")
    venv.create(tmp_path / "pvenv", with_pip=False)
    (site,) = (tmp_path / "pvenv" / "lib").glob("python*/site-packages")
    models = site / "django" / "db" / "models"
    models.mkdir(parents=True)
    (site / "django" / "__init__.py").write_text("", encoding="utf-8")
    (site / "django" / "db" / "__init__.py").write_text("", encoding="utf-8")
    (models / "__init__.py").write_text(
        "class Model:\n    pass\n\n\nclass CharField:\n    def __init__(self, max_length: int) -> None:\n        self.max_length = max_length\n",
        encoding="utf-8",
    )
    (site / "Django-5.2.0.dist-info").mkdir()
    monkeypatch.setenv(
        "FACHWERK_MCP_PYTHON", str(tmp_path / "pvenv" / "bin" / "python")
    )
    return root, site


async def write(dirs: Dirs, root: Path) -> str:
    async with Client(production_server(dirs, root)) as client:
        failed, text = await call(
            client, "code_write_file", path="models.py", content=MODEL
        )
        assert not failed, text
        _, status = await call(client, "fachwerk", topic="status")
    return text + "\n" + status


@pytest.mark.anyio
async def test_django_without_stubs_raises_no_false_findings(
    django_project: tuple[Path, Path], dirs: Dirs
) -> None:
    root, _ = django_project
    text = await write(dirs, root)
    assert "has no attribute `objects`" not in text
    assert "0 new findings" in text
    assert "Django is installed without django-stubs" in text
    assert not list(root.glob("*.toml")), "nothing is written into the project"
    assert list((dirs.state / "ty").glob("ty-django-*.toml"))


@pytest.mark.anyio
async def test_a_ty_configuration_of_the_project_wins(
    django_project: tuple[Path, Path], dirs: Dirs
) -> None:
    root, _ = django_project
    (root / "ty.toml").write_text("", encoding="utf-8")
    text = await write(dirs, root)
    assert "Django is installed without django-stubs" not in text
    assert "has no attribute `objects`" in text
    assert "Cannot resolve imported module" not in text


@pytest.mark.anyio
async def test_with_django_stubs_installed_ty_gets_no_extra_configuration(
    django_project: tuple[Path, Path], dirs: Dirs
) -> None:
    root, site = django_project
    (site / "django_stubs-5.2.0.dist-info").mkdir()
    text = await write(dirs, root)
    assert "Django is installed without django-stubs" not in text
    assert "has no attribute `objects`" in text
    assert not (dirs.state / "ty").exists()
