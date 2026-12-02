"""Business functions of the blog (plain functions, easy to test)."""

from blog.models import Article


def published_titles(limit: int = 10) -> list[str]:
    """Return the titles of the published articles."""
    rows = Article.objects.filter(published=True).order_by("title")[:limit]
    return [row.headline() for row in rows]


def count_by_author() -> list[tuple[str, int]]:
    """Return how many articles each author wrote (raw SQL on purpose)."""
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT a.name, COUNT(*) FROM blog_author a JOIN blog_article b ON b.author_id = a.id GROUP BY a.name"
        )
        return list(cursor.fetchall())


def slugify_title(title: str) -> str:
    """Return a simple slug of a title."""
    return "-".join(title.lower().split())
