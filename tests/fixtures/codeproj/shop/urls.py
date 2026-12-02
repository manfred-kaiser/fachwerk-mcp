"""Root URLs of the sample project."""

from django.urls import include, path

urlpatterns = [
    path("blog/", include("blog.urls")),
]
