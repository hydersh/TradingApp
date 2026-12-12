from decimal import Decimal

from django.db import models


class Portfolio(models.Model):
    """A paper-trading account (no real money involved)."""

    name = models.CharField(max_length=100, unique=True)
    starting_cash = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("100000.00"))
    cash = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("100000.00"))
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Trade(models.Model):
    BUY = "BUY"
    SELL = "SELL"
    SIDE_CHOICES = [(BUY, "Buy"), (SELL, "Sell")]

    portfolio = models.ForeignKey(Portfolio, on_delete=models.CASCADE, related_name="trades")
    symbol = models.CharField(max_length=12)
    side = models.CharField(max_length=4, choices=SIDE_CHOICES)
    quantity = models.PositiveIntegerField()
    price = models.DecimalField(max_digits=12, decimal_places=4)
    strategy = models.CharField(max_length=50, blank=True, help_text="Strategy that prompted the trade (optional)")
    executed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-executed_at", "-id"]

    def __str__(self):
        return f"{self.side} {self.quantity} {self.symbol} @ {self.price}"

    @property
    def value(self):
        return self.price * self.quantity
