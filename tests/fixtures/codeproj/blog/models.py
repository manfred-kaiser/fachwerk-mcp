"""Models of the blog."""

from django.db import models


class Author(models.Model):
    """The person who writes articles."""

    name = models.CharField(max_length=80)

    def __str__(self) -> str:
        """Return the name."""
        return self.name


class Article(models.Model):
    """A blog article."""

    title = models.CharField(max_length=120, unique=True)
    author = models.ForeignKey(
        Author, on_delete=models.CASCADE, related_name="articles"
    )
    published = models.BooleanField(default=False)

    class Meta:
        ordering = ["title"]

    def __str__(self) -> str:
        """Return the title."""
        return self.title

    def publish(self) -> None:
        """Mark the article as published."""
        self.published = True
        self.save()

    def headline(self, width: int = 40) -> str:
        """Return the title cut at `width` characters."""
        if len(self.title) <= width:
            return self.title
        return self.title[: width - 1] + "…"


class Comment(models.Model):
    """A comment below an article."""

    article = models.ForeignKey(Article, on_delete=models.CASCADE)
    text = models.TextField(blank=True)
