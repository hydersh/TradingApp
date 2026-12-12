import re

from django import forms

from .models import Trade
from .services.strategies import STRATEGIES

SYMBOL_RE = re.compile(r"^[A-Z0-9.\-^]{1,12}$")


def clean_symbol(value: str) -> str:
    value = (value or "").upper().strip()
    if not SYMBOL_RE.match(value):
        raise forms.ValidationError("Enter a valid ticker symbol, e.g. AAPL.")
    return value


class TradeForm(forms.Form):
    symbol = forms.CharField(max_length=12)
    side = forms.ChoiceField(choices=Trade.SIDE_CHOICES)
    quantity = forms.IntegerField(min_value=1, max_value=1_000_000)
    strategy = forms.ChoiceField(
        required=False,
        choices=[("", "Manual")] + [(k, c.name) for k, c in STRATEGIES.items()],
    )

    def clean_symbol(self):
        return clean_symbol(self.cleaned_data["symbol"])
