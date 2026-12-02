"""Views of the blog."""

from django.http import HttpRequest, HttpResponse
from django.views import View

from blog.services import published_titles


class ArticleList(View):
    """The list of published articles."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """Answer with the titles, one per line."""
        return HttpResponse("\n".join(published_titles()), content_type="text/plain")


def detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Answer with the number of the article."""
    return HttpResponse(f"article {pk}")
