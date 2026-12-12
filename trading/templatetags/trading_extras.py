from django import template

register = template.Library()


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def pct(value, digits=2):
    """12.345 -> '+12.35%'"""
    if value is None or value == "":
        return "—"
    try:
        return f"{float(value):+.{int(digits)}f}%"
    except (TypeError, ValueError):
        return "—"


@register.filter
def num(value, digits=2):
    if value is None or value == "":
        return "—"
    try:
        return f"{float(value):,.{int(digits)}f}"
    except (TypeError, ValueError):
        return "—"


@register.filter
def money(value):
    if value is None:
        return "—"
    v = float(value)
    return f"-${abs(v):,.2f}" if v < 0 else f"${v:,.2f}"


@register.filter
def tone(value):
    """CSS class for positive / negative numbers."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    return "up" if v > 0 else "down" if v < 0 else ""


@register.filter
def compact(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "—"
    for unit, size in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(v) >= size:
            return f"{v / size:.1f}{unit}"
    return f"{v:.0f}"


@register.filter
def signal_class(signal):
    return {"BUY": "sig-buy", "SELL": "sig-sell", "LONG": "sig-long", "FLAT": "sig-flat"}.get(signal, "")


@register.filter
def metric_value(row, metric):
    """Format the ranking metric for a dashboard row."""
    v = row.get(metric)
    if v is None:
        return "—"
    if metric.startswith("change") or metric in ("trend_score",):
        return pct(v)
    if metric == "volatility":
        return f"{v:.1f}%"
    if metric == "volume_ratio":
        return f"{v:.2f}×"
    if metric == "bullish_count":
        return f"{v}/5"
    if metric == "rsi":
        return f"{v:.1f}"
    return num(v)
