"""Models of the shop."""

from django.db import models


class Product(models.Model):
    """Something that can be bought."""

    name = models.CharField(max_length=80)
    price_cents = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        """Return the name."""
        return self.name

    def price_text(self) -> str:
        """Return the price as text with two decimals."""
        return f"{self.price_cents / 100:.2f}"


class Order(models.Model):
    """One purchase of a product."""

    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="orders"
    )
    amount = models.PositiveSmallIntegerField(default=1)

    def total_cents(self) -> int:
        """Return the price of all items."""
        return self.product.price_cents * self.amount
