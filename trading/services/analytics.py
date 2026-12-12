"""Per-stock metrics and the Top-10 rankings shown on the dashboard."""
from __future__ import annotations

import math

import pandas as pd

from . import data, indicators as ind
from .strategies import STRATEGIES, backtest

RANKINGS = {
    # key: (label, metric, descending?, help text)
    "gainers": ("Top gainers", "change_1d", True, "Largest % rise over the last trading day."),
    "losers": ("Top losers", "change_1d", False, "Largest % fall over the last trading day."),
    "weekly": ("Best week", "change_5d", True, "Largest % rise over the last 5 trading days."),
    "momentum": ("Momentum", "change_21d", True, "Largest % rise over the last month (21 trading days)."),
    "trend": ("Strongest trend", "trend_score", True,
              "Average of: % above the 50-day SMA, % the 50-day SMA is above the 200-day SMA, and 1-month return."),
    "consensus": ("Strategy consensus", "bullish_count", True,
                  "How many of the five strategies are currently long the stock."),
    "volume": ("Unusual volume", "volume_ratio", True, "Today's volume vs. its 20-day average."),
    "volatile": ("Most volatile", "volatility", True, "Annualised volatility of daily returns over the last month."),
    "oversold": ("Most oversold", "rsi", False, "Lowest 14-day RSI (below 30 is traditionally 'oversold')."),
}


def _pct(a, b):
    return (a / b - 1) * 100 if b else None


def _num(x):
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else x


def sparkline(close: pd.Series, n: int = 30, width: int = 100, height: int = 28) -> str:
    pts = close.tail(n).to_list()
    if len(pts) < 2:
        return ""
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or 1
    step = width / (len(pts) - 1)
    return " ".join(f"{i * step:.1f},{height - (p - lo) / span * (height - 2) - 1:.1f}" for i, p in enumerate(pts))


def classify_trend(price, sma50, sma200) -> str:
    if sma50 is None:
        return "Not enough data"
    if sma200 is not None:
        if price > sma50 > sma200:
            return "Strong uptrend"
        if price < sma50 < sma200:
            return "Strong downtrend"
    if price > sma50:
        return "Uptrend"
    if price < sma50:
        return "Downtrend"
    return "Sideways"


def compute_metrics(symbol: str, df: pd.DataFrame, with_strategies: bool = True) -> dict:
    close, volume = df["Close"].astype(float), df["Volume"].astype(float)
    price = float(close.iloc[-1])

    def change(n):
        return _num(_pct(price, close.iloc[-1 - n])) if len(close) > n else None

    sma20 = _num(ind.sma(close, 20).iloc[-1])
    sma50 = _num(ind.sma(close, 50).iloc[-1])
    sma200 = _num(ind.sma(close, 200).iloc[-1])
    rsi = _num(ind.rsi(close).iloc[-1])
    volatility = _num(close.pct_change().tail(21).std() * math.sqrt(252) * 100)
    avg_vol = volume.iloc[-21:-1].mean() if len(volume) > 21 else None
    volume_ratio = _num(volume.iloc[-1] / avg_vol) if avg_vol else None

    parts = [p for p in (
        _pct(price, sma50) if sma50 else None,
        _pct(sma50, sma200) if sma50 and sma200 else None,
        change(21),
    ) if p is not None]
    trend_score = sum(parts) / len(parts) if parts else None

    m = {
        "symbol": symbol,
        "name": data.company_name(symbol),
        "price": price,
        "change_1d": change(1),
        "change_abs_1d": price - float(close.iloc[-2]) if len(close) > 1 else None,
        "change_5d": change(5),
        "change_21d": change(21),
        "change_63d": change(63),
        "change_252d": change(252),
        "sma20": sma20, "sma50": sma50, "sma200": sma200,
        "rsi": rsi,
        "volatility": volatility,
        "volume": float(volume.iloc[-1]),
        "volume_ratio": volume_ratio,
        "trend": classify_trend(price, sma50, sma200),
        "trend_score": _num(trend_score),
        "high_52w": float(df["High"].tail(252).max()),
        "low_52w": float(df["Low"].tail(252).min()),
        "sparkline": sparkline(close),
        "last_date": close.index[-1].date(),
        "source": df.attrs.get("source", "unknown"),
    }

    if with_strategies:
        signals = {}
        for key, cls in STRATEGIES.items():
            signals[key] = backtest(df, cls()).signal
        m["signals"] = signals
        m["bullish_count"] = sum(s in ("BUY", "LONG") for s in signals.values())
    return m


def market_snapshot(symbols: list[str] | None = None) -> list[dict]:
    symbols = symbols or data.universe()
    cache_key = ("snapshot", data.configured_source(), tuple(symbols))
    hit = data._cache_get(cache_key)
    if hit is not None:
        return hit
    histories = data.get_many(symbols)
    rows = [compute_metrics(sym, histories[sym]) for sym in symbols if sym in histories]
    data._cache_set(cache_key, rows)
    return rows


def top_n(rows: list[dict], ranking: str = "gainers", n: int = 10) -> list[dict]:
    _, metric, desc, _ = RANKINGS.get(ranking, RANKINGS["gainers"])
    valid = [r for r in rows if r.get(metric) is not None]
    tiebreak = "change_1d"
    return sorted(
        valid,
        key=lambda r: (r[metric], r.get(tiebreak) or 0),
        reverse=desc,
    )[:n]


def market_summary(rows: list[dict]) -> dict:
    changes = [r["change_1d"] for r in rows if r.get("change_1d") is not None]
    return {
        "count": len(rows),
        "advancers": sum(c > 0 for c in changes),
        "decliners": sum(c < 0 for c in changes),
        "avg_change": sum(changes) / len(changes) if changes else 0,
        "uptrends": sum("uptrend" in r["trend"].lower() for r in rows),
        "simulated": any(r["source"] == "simulated" for r in rows),
        "as_of": max((r["last_date"] for r in rows), default=None),
    }


def strategy_scan(strategy_key: str, symbols: list[str] | None = None) -> list[dict]:
    """Backtest one strategy across the universe."""
    symbols = symbols or data.universe()
    cls = STRATEGIES[strategy_key]
    histories = data.get_many(symbols)
    out = []
    for sym in symbols:
        df = histories.get(sym)
        if df is None:
            continue
        r = backtest(df, cls())
        out.append({
            "symbol": sym, "name": data.company_name(sym), "price": float(df["Close"].iloc[-1]),
            "result": r,
        })
    return sorted(out, key=lambda x: x["result"].total_return, reverse=True)
