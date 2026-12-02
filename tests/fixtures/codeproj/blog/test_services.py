"""Tests of the blog services (fixture: not collected by the tests of the editor)."""

from blog.services import slugify_title


def test_slugify_title() -> None:
    """A title becomes a slug."""
    assert slugify_title("Hello World") == "hello-world"
