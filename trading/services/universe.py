"""Dynamic stock selection.

Instead of a fixed list, the app can choose which stocks to track. It scores a
larger candidate pool (~100 large US stocks) with a selection method and keeps
the best N (30 by default). The dashboard, scanner and API then rank and trade
only those N.

Steps:
1. Eligibility: drop stocks with too little history, a price under
   STOCK_MIN_PRICE, or average daily dollar volume under STOCK_MIN_DOLLAR_VOLUME.
2. Factors: compute momentum, relative strength vs SPY, trend, volatility, RSI,
   52-week-high proximity and liquidity for every eligible stock.
3. Score: the chosen method combines factors (or backtest results) into one
   score. Some methods also have a filter, e.g. "trend" only wants stocks above
   their 200-day average. If too few pass the filter, the best of the rest
   fill the gap and are marked as backfill.
4. Diversify: no more than STOCK_MAX_PER_SECTOR picks from one sector.

Results are cached per data source, method and day.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable

import numpy as np
import pandas as pd

from . import data, indicators as ind
from .strategies import STRATEGIES, backtest

DEFAULT_METHOD = "composite"


@dataclass(frozen=True)
class Method:
    key: str
    name: str
    group: str
    description: str
    score: Callable[[pd.DataFrame], pd.Series] | None = None
    filter: Callable[[pd.DataFrame], pd.Series] | None = None
    score_label: str = "Score"


# --------------------------------------------------------------------------
# Factor table
# --------------------------------------------------------------------------
def _ret(close: pd.Series, start: int, end: int = 0):
    """Return from `start` bars ago to `end` bars ago."""
    if len(close) <= start:
        return np.nan
    return close.iloc[-1 - end] / close.iloc[-1 - start] - 1


def compute_factors(histories: dict[str, pd.DataFrame], benchmark: pd.DataFrame | None) -> pd.DataFrame:
    min_price = float(data._setting("STOCK_MIN_PRICE", 5))
    min_dollar_vol = float(data._setting("STOCK_MIN_DOLLAR_VOLUME", 20_000_000))
    bench = benchmark["Close"] if benchmark is not None else None
    b3, b6 = (_ret(bench, 63), _ret(bench, 126)) if bench is not None else (0.0, 0.0)

    rows = []
    for sym, df in histories.items():
        close, volume = df["Close"].astype(float), df["Volume"].astype(float)
        price = float(close.iloc[-1])
        dollar_vol = float((close * volume).tail(20).mean())
        sma50, sma200 = ind.sma(close, 50), ind.sma(close, 200)
        s50, s200 = sma50.iloc[-1], sma200.iloc[-1]

        reason = ""
        if len(close) < 130:
            reason = "Less than 6 months of history"
        elif price < min_price:
            reason = f"Price below ${min_price:g}"
        elif dollar_vol < min_dollar_vol:
            reason = "Not liquid enough"

        rows.append({
            "symbol": sym,
            "name": data.company_name(sym),
            "sector": data.sector(sym),
            "price": price,
            "bars": len(close),
            "dollar_volume": dollar_vol,
            # Classic 12-1 momentum: last 12 months, skipping the most recent month
            "mom_12_1": _ret(close, 252, 21) * 100,
            "ret_6m": _ret(close, 126) * 100,
            "ret_3m": _ret(close, 63) * 100,
            "ret_1m": _ret(close, 21) * 100,
            "rs_3m": (_ret(close, 63) - b3) * 100,
            "rs_6m": (_ret(close, 126) - b6) * 100,
            "vol_3m": float(close.pct_change().tail(63).std() * np.sqrt(252) * 100),
            "above_sma200": (price / s200 - 1) * 100 if pd.notna(s200) else np.nan,
            "sma50_over_200": (s50 / s200 - 1) * 100 if pd.notna(s200) else np.nan,
            "sma50_slope": (s50 / sma50.iloc[-22] - 1) * 100 if len(sma50.dropna()) > 22 else np.nan,
            "rsi": float(ind.rsi(close).iloc[-1]),
            "near_high": price / float(df["High"].tail(252).max()) * 100,
            "eligible": reason == "",
            "excluded_reason": reason,
        })
    return pd.DataFrame(rows).set_index("symbol") if rows else pd.DataFrame()


def _rank(s: pd.Series, ascending: bool = True) -> pd.Series:
    """Percentile rank 0..1 (higher = better when ascending=True)."""
    return s.rank(pct=True, ascending=ascending)


def _blend(f: pd.DataFrame, parts: list[tuple[str, float, bool]]) -> pd.Series:
    """Weighted average of percentile ranks; ignores missing factors per stock."""
    total = pd.Series(0.0, index=f.index)
    weight = pd.Series(0.0, index=f.index)
    for col, w, higher_is_better in parts:
        r = _rank(f[col], ascending=higher_is_better)
        total += r.fillna(0) * w
        weight += r.notna() * w
    return (total / weight.replace(0, np.nan)) * 100


# --------------------------------------------------------------------------
# Selection methods
# --------------------------------------------------------------------------
FACTOR_METHODS = [
    Method(
        "composite", "Multi-factor composite", "Market factors",
        "Blends 12-1 month momentum (30%), 6-month strength vs the S&P 500 (20%), "
        "distance above the 200-day average (20%), 50-day trend slope (10%) and low volatility (20%).",
        score=lambda f: _blend(f, [("mom_12_1", .30, True), ("rs_6m", .20, True), ("above_sma200", .20, True),
                                   ("sma50_slope", .10, True), ("vol_3m", .20, False)]),
    ),
    Method(
        "momentum", "Momentum (12-1 month)", "Market factors",
        "Stocks with the biggest gains over the past year, skipping the last month to avoid short-term reversals.",
        score=lambda f: f["mom_12_1"], score_label="12-1M return",
    ),
    Method(
        "relative_strength", "Relative strength vs S&P 500", "Market factors",
        "Stocks beating the S&P 500 (SPY) by the most over 3 and 6 months.",
        score=lambda f: _blend(f, [("rs_3m", .5, True), ("rs_6m", .5, True)]),
    ),
    Method(
        "trend", "Trend following", "Market factors",
        "Only stocks above their 200-day average with the 50-day above the 200-day, "
        "ranked by trend strength and slope.",
        score=lambda f: _blend(f, [("above_sma200", .4, True), ("sma50_over_200", .3, True), ("sma50_slope", .3, True)]),
        filter=lambda f: (f["above_sma200"] > 0) & (f["sma50_over_200"] > 0),
    ),
    Method(
        "new_highs", "Near 52-week highs", "Market factors",
        "Stocks trading closest to their 52-week high (breakout candidates).",
        score=lambda f: f["near_high"], score_label="% of 52w high",
    ),
    Method(
        "pullback", "Buy the dip (pullbacks in uptrends)", "Market factors",
        "Stocks in a long-term uptrend (above the 200-day average) that are short-term oversold (lowest RSI).",
        score=lambda f: 100 - f["rsi"],
        filter=lambda f: f["above_sma200"] > 0,
        score_label="100 − RSI",
    ),
    Method(
        "low_volatility", "Low volatility (defensive)", "Market factors",
        "The steadiest stocks: lowest 3-month volatility.",
        score=lambda f: -f["vol_3m"], score_label="−Volatility",
    ),
    Method(
        "liquidity", "Most traded", "Market factors",
        "Highest average daily dollar volume, which roughly tracks the biggest companies.",
        score=lambda f: f["dollar_volume"] / 1e6, score_label="$M / day",
    ),
]

STRATEGY_METHODS = [
    Method(
        f"fit_{key}", f"Best for {cls.name}", "Strategy fit",
        f"Stocks where the {cls.name} strategy had the best risk-adjusted backtest (Sharpe ratio, "
        "at least 3 trades) over the past ~2 years. Past fit doesn't guarantee future results.",
        score_label="Backtest Sharpe",
    )
    for key, cls in STRATEGIES.items()
]

FIXED_METHOD = Method(
    "fixed", "Fixed list", "Manual",
    "The hand-picked STOCK_UNIVERSE list from settings.py. No scoring.",
)

METHODS: dict[str, Method] = {m.key: m for m in [*FACTOR_METHODS, *STRATEGY_METHODS, FIXED_METHOD]}


def method_groups() -> list[tuple[str, list[Method]]]:
    groups: dict[str, list[Method]] = {}
    for m in METHODS.values():
        groups.setdefault(m.group, []).append(m)
    return list(groups.items())


def _strategy_fit_scores(histories, eligible: list[str], strategy_key: str):
    cls = STRATEGIES[strategy_key]
    scores, trades = {}, {}
    for sym in eligible:
        r = backtest(histories[sym], cls())
        scores[sym], trades[sym] = r.sharpe, r.num_trades
    return pd.Series(scores, dtype=float), pd.Series(trades, dtype=float)


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------
def settings_size() -> int:
    return int(data._setting("STOCK_UNIVERSE_SIZE", 30))


def select(method_key: str = DEFAULT_METHOD, size: int | None = None) -> dict:
    """Score the pool and pick the top `size` stocks.

    Returns {"method", "symbols", "rows", "size", ...}; rows covers every
    candidate (ranked, with factors and why it was or wasn't chosen).
    """
    method = METHODS.get(method_key, METHODS[DEFAULT_METHOD])
    size = size or settings_size()
    cache_key = ("universe", data.configured_source(), method.key, size, date.today(),
                 data._setting("STOCK_MAX_PER_SECTOR", 8), data._setting("STOCK_MIN_PRICE", 5),
                 data._setting("STOCK_MIN_DOLLAR_VOLUME", 20_000_000), tuple(data.candidate_pool()))
    hit = data._cache_get(cache_key)
    if hit is not None:
        return hit

    if method.key == "fixed":
        symbols = data.universe()[:size] if size else data.universe()
        result = {"method": method, "symbols": symbols, "rows": [], "size": len(symbols),
                  "pool_size": len(symbols), "eligible": len(symbols), "backfilled": 0}
        data._cache_set(cache_key, result)
        return result

    pool = data.candidate_pool()
    histories = data.get_many(pool + [data.BENCHMARK])
    benchmark = histories.pop(data.BENCHMARK, None)
    factors = compute_factors({s: histories[s] for s in pool if s in histories}, benchmark)
    if factors.empty:
        return select("fixed", size)

    eligible = factors[factors["eligible"]]
    if method.score is not None:
        score = method.score(eligible)
        passed = method.filter(eligible) if method.filter else pd.Series(True, index=eligible.index)
    else:  # strategy fit
        strategy_key = method.key.removeprefix("fit_")
        score, n_trades = _strategy_fit_scores(histories, list(eligible.index), strategy_key)
        passed = n_trades >= 3

    factors["score"] = score
    factors["passed_filter"] = passed.reindex(factors.index).fillna(False).astype(bool)

    # Rank: stocks that pass the method's filter first, then the rest (backfill)
    ranked = factors[factors["eligible"] & factors["score"].notna()].sort_values(
        ["passed_filter", "score"], ascending=[False, False])

    max_per_sector = int(data._setting("STOCK_MAX_PER_SECTOR", 8)) or size
    chosen, sector_count, capped = [], {}, set()
    for sym, row in ranked.iterrows():
        if len(chosen) >= size:
            break
        if sector_count.get(row["sector"], 0) >= max_per_sector:
            capped.add(sym)
            continue
        chosen.append(sym)
        sector_count[row["sector"]] = sector_count.get(row["sector"], 0) + 1

    chosen_set = set(chosen)
    rows = []
    for rank, (sym, row) in enumerate(ranked.iterrows(), start=1):
        d = row.to_dict()
        d.update(symbol=sym, rank=rank, selected=sym in chosen_set,
                 backfill=sym in chosen_set and not row["passed_filter"])
        if not d["selected"]:
            if sym in capped:
                d["excluded_reason"] = d["excluded_reason"] or f"Sector cap ({max_per_sector})"
            elif not row["passed_filter"]:
                d["excluded_reason"] = d["excluded_reason"] or "Failed method filter"
            else:
                d["excluded_reason"] = d["excluded_reason"] or "Ranked below cut-off"
        rows.append(_clean_row(d))
    for sym, row in factors[~factors.index.isin(ranked.index)].iterrows():
        d = row.to_dict()
        d.update(symbol=sym, rank=None, selected=False, backfill=False,
                 excluded_reason=d["excluded_reason"] or "No score")
        rows.append(_clean_row(d))

    result = {
        "method": method,
        "symbols": chosen,
        "rows": rows,
        "size": len(chosen),
        "pool_size": len(factors),
        "eligible": int(factors["eligible"].sum()),
        "backfilled": sum(r["backfill"] for r in rows),
        "sectors": dict(sorted(sector_count.items(), key=lambda kv: -kv[1])),
    }
    data._cache_set(cache_key, result)
    return result


def _clean_row(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, (np.floating, float)):
            v = None if not np.isfinite(v) else float(v)
        elif isinstance(v, np.bool_):
            v = bool(v)
        elif isinstance(v, np.integer):
            v = int(v)
        out[k] = v
    return out


def symbols_for(method_key: str) -> list[str]:
    return select(method_key)["symbols"]


def method_from_request(request) -> str:
    """?universe=<key> switches method and remembers it in the session."""
    key = request.GET.get("universe")
    if key in METHODS:
        request.session["universe_method"] = key
        return key
    stored = request.session.get("universe_method")
    if stored in METHODS:
        return stored
    default = str(data._setting("STOCK_UNIVERSE_METHOD", DEFAULT_METHOD))
    return default if default in METHODS else DEFAULT_METHOD
