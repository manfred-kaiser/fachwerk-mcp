"""Views of the shop."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from shop.models import Product


def product_list(request: HttpRequest) -> HttpResponse:
    """Show all products."""
    return render(
        request, "shop/product_list.html", {"products": Product.objects.all()}
    )
