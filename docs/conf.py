"""Sphinx configuration."""

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fachwerk_mcp import __version__

project = "fachwerk-mcp"
author = "The Fachwerk authors"
# Sphinx's own mandated config variable name - can't be renamed.
copyright = f"{dt.datetime.now(tz=dt.UTC).year}, {author}"  # noqa: A001 # pylint: disable=redefined-builtin
version = __version__

extensions = [
    "sphinx_copybutton",
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",
    "sphinx.ext.intersphinx",
    "myst_parser",
]

myst_enable_extensions = ["colon_fence"]
myst_heading_anchors = 3

html_theme = "sphinx_rtd_theme"
html_logo = "_static/icon.svg"
html_static_path = ["_static"]
html_theme_options = {"navigation_depth": 1, "logo_only": False}
html_context = {
    "display_github": True,
    "github_user": "manfred-kaiser",
    "github_repo": "fachwerk-mcp",
    "github_version": "main",
    "conf_py_path": "/docs/",
}

intersphinx_mapping = {"python": ("https://docs.python.org/3", None)}

autoclass_content = "both"
toc_object_entries = False
copybutton_prompt_text = r">>> |\.\.\. |\$ "
copybutton_prompt_is_regexp = True

language = "en"
exclude_patterns: list[str] = []
