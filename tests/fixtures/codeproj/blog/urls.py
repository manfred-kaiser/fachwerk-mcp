"""URLs of the blog."""

from django.urls import path

from blog import views

urlpatterns = [
    path("", views.ArticleList.as_view(), name="article-list"),
    path("<int:pk>/", views.detail, name="article-detail"),
]
