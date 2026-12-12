"""Market data provider.

Uses Yahoo Finance (via the ``yfinance`` package) when it is installed and
reachable, and falls back to a deterministic simulated market otherwise, so
the app always runs - even offline.

Set ``STOCK_DATA_SOURCE`` (Django setting or environment variable) to:
    "auto"       - yfinance if available, else simulated (default)
    "yfinance"   - same as auto, but intended for live data
    "simulated"  - always use simulated data
"""
from __future__ import annotations

import os
import threading
import time
import zlib
from datetime import date

import numpy as np
import pandas as pd

DEFAULT_UNIVERSE = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "JPM", "V",
    "MA", "UNH", "XOM", "JNJ", "WMT", "PG", "HD", "COST", "NFLX", "AMD",
    "CRM", "ORCL", "ADBE", "KO", "PEP", "BAC", "DIS", "INTC", "CSCO", "PFE",
]

# Candidate pool the dynamic selector chooses from: ~100 large, liquid US
# stocks across every sector. symbol -> (company, sector)
POOL = {
    # Technology
    "AAPL": ("Apple", "Technology"), "MSFT": ("Microsoft", "Technology"),
    "NVDA": ("NVIDIA", "Technology"), "AVGO": ("Broadcom", "Technology"),
    "ORCL": ("Oracle", "Technology"), "CRM": ("Salesforce", "Technology"),
    "ADBE": ("Adobe", "Technology"), "AMD": ("AMD", "Technology"),
    "CSCO": ("Cisco", "Technology"), "INTC": ("Intel", "Technology"),
    "QCOM": ("Qualcomm", "Technology"), "TXN": ("Texas Instruments", "Technology"),
    "INTU": ("Intuit", "Technology"), "IBM": ("IBM", "Technology"),
    "NOW": ("ServiceNow", "Technology"), "AMAT": ("Applied Materials", "Technology"),
    "MU": ("Micron", "Technology"), "ADI": ("Analog Devices", "Technology"),
    "LRCX": ("Lam Research", "Technology"), "PANW": ("Palo Alto Networks", "Technology"),
    # Communication
    "GOOGL": ("Alphabet", "Communication"), "META": ("Meta Platforms", "Communication"),
    "NFLX": ("Netflix", "Communication"), "DIS": ("Disney", "Communication"),
    "T": ("AT&T", "Communication"), "VZ": ("Verizon", "Communication"),
    "CMCSA": ("Comcast", "Communication"), "TMUS": ("T-Mobile US", "Communication"),
    # Consumer
    "AMZN": ("Amazon", "Consumer"), "TSLA": ("Tesla", "Consumer"),
    "HD": ("Home Depot", "Consumer"), "MCD": ("McDonald's", "Consumer"),
    "NKE": ("Nike", "Consumer"), "SBUX": ("Starbucks", "Consumer"),
    "LOW": ("Lowe's", "Consumer"), "BKNG": ("Booking Holdings", "Consumer"),
    "TGT": ("Target", "Consumer"), "UBER": ("Uber", "Consumer"),
    # Staples
    "WMT": ("Walmart", "Staples"), "PG": ("Procter & Gamble", "Staples"),
    "COST": ("Costco", "Staples"), "KO": ("Coca-Cola", "Staples"),
    "PEP": ("PepsiCo", "Staples"), "PM": ("Philip Morris", "Staples"),
    "MO": ("Altria", "Staples"), "CL": ("Colgate-Palmolive", "Staples"),
    "MDLZ": ("Mondelez", "Staples"),
    # Healthcare
    "LLY": ("Eli Lilly", "Healthcare"), "UNH": ("UnitedHealth", "Healthcare"),
    "JNJ": ("Johnson & Johnson", "Healthcare"), "ABBV": ("AbbVie", "Healthcare"),
    "MRK": ("Merck", "Healthcare"), "PFE": ("Pfizer", "Healthcare"),
    "TMO": ("Thermo Fisher", "Healthcare"), "ABT": ("Abbott", "Healthcare"),
    "DHR": ("Danaher", "Healthcare"), "AMGN": ("Amgen", "Healthcare"),
    "GILD": ("Gilead", "Healthcare"), "ISRG": ("Intuitive Surgical", "Healthcare"),
    "BMY": ("Bristol-Myers Squibb", "Healthcare"), "CVS": ("CVS Health", "Healthcare"),
    "MDT": ("Medtronic", "Healthcare"), "SYK": ("Stryker", "Healthcare"),
    # Financials
    "BRK-B": ("Berkshire Hathaway", "Financials"), "JPM": ("JPMorgan Chase", "Financials"),
    "V": ("Visa", "Financials"), "MA": ("Mastercard", "Financials"),
    "BAC": ("Bank of America", "Financials"), "WFC": ("Wells Fargo", "Financials"),
    "GS": ("Goldman Sachs", "Financials"), "MS": ("Morgan Stanley", "Financials"),
    "C": ("Citigroup", "Financials"), "SCHW": ("Charles Schwab", "Financials"),
    "AXP": ("American Express", "Financials"), "BLK": ("BlackRock", "Financials"),
    "SPGI": ("S&P Global", "Financials"), "CB": ("Chubb", "Financials"),
    "PGR": ("Progressive", "Financials"),
    # Industrials
    "CAT": ("Caterpillar", "Industrials"), "DE": ("Deere", "Industrials"),
    "HON": ("Honeywell", "Industrials"), "GE": ("GE Aerospace", "Industrials"),
    "UNP": ("Union Pacific", "Industrials"), "UPS": ("UPS", "Industrials"),
    "RTX": ("RTX", "Industrials"), "LMT": ("Lockheed Martin", "Industrials"),
    "BA": ("Boeing", "Industrials"), "ETN": ("Eaton", "Industrials"),
    # Energy
    "XOM": ("Exxon Mobil", "Energy"), "CVX": ("Chevron", "Energy"),
    "COP": ("ConocoPhillips", "Energy"), "SLB": ("SLB", "Energy"),
    "EOG": ("EOG Resources", "Energy"),
    # Utilities, real estate, materials
    "NEE": ("NextEra Energy", "Utilities"), "DUK": ("Duke Energy", "Utilities"),
    "SO": ("Southern Co.", "Utilities"), "AMT": ("American Tower", "Real Estate"),
    "PLD": ("Prologis", "Real Estate"), "LIN": ("Linde", "Materials"),
    "APD": ("Air Products", "Materials"),
}
CANDIDATE_POOL = list(POOL)
BENCHMARK = "SPY"  # used for relative-strength scoring

COMPANY_NAMES = {sym: name for sym, (name, _) in POOL.items()}
COMPANY_NAMES[BENCHMARK] = "S&P 500 ETF"

COLUMNS = ["Open", "High", "Low", "Close", "Volume"]
HISTORY_BARS = 504  # ~2 trading years, enough for a 200-day average + backtest


def _setting(name: str, default):
    try:
        from django.conf import settings

        if settings.configured:
            return getattr(settings, name, os.environ.get(name, default))
    except Exception:  # Django not installed / not configured
        pass
    return os.environ.get(name, default)


def universe() -> list[str]:
    """The fixed, hand-picked list (used by the 'Fixed list' selection method)."""
    return list(_setting("STOCK_UNIVERSE", DEFAULT_UNIVERSE))


def candidate_pool() -> list[str]:
    """The larger pool the dynamic selector scores and picks from."""
    return list(_setting("STOCK_CANDIDATE_POOL", CANDIDATE_POOL))


def company_name(symbol: str) -> str:
    return COMPANY_NAMES.get(symbol.upper(), symbol.upper())


def sector(symbol: str) -> str:
    return POOL.get(symbol.upper(), ("", "Other"))[1]


def configured_source() -> str:
    src = str(_setting("STOCK_DATA_SOURCE", "auto")).lower()
    if src == "simulated":
        return "simulated"
    try:
        import yfinance  # noqa: F401
    except ImportError:
        return "simulated"
    return "yfinance"


# --------------------------------------------------------------------------
# Tiny thread-safe TTL cache (keeps the app snappy without extra setup)
# --------------------------------------------------------------------------
_cache: dict = {}
_lock = threading.Lock()


def _cache_get(key):
    ttl = int(_setting("STOCK_CACHE_SECONDS", 600))
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    return None


def _cache_set(key, value):
    with _lock:
        _cache[key] = (time.time(), value)


def clear_cache():
    with _lock:
        _cache.clear()


# --------------------------------------------------------------------------
# Simulated market
# --------------------------------------------------------------------------
def simulate_history(symbol: str, bars: int = HISTORY_BARS, as_of: date | None = None) -> pd.DataFrame:
    """Realistic-looking OHLCV series. Deterministic per symbol and day."""
    as_of = as_of or date.today()
    base = zlib.crc32(symbol.upper().encode())
    rng = np.random.default_rng(zlib.crc32(f"{symbol.upper()}|{as_of.isoformat()}".encode()))

    dates = pd.bdate_range(end=pd.Timestamp(as_of), periods=bars)
    start_price = 20 + base % 480
    sigma = 0.18 + (base % 37) / 100  # annual vol 18%-54%
    daily_sigma = sigma / np.sqrt(252)

    # Drift regimes that change every ~40-90 bars -> trends and reversals
    drift = np.empty(bars)
    i = 0
    while i < bars:
        length = int(rng.integers(40, 90))
        drift[i:i + length] = rng.normal(0.10, 0.45) / 252
        i += length

    shocks = rng.standard_t(4, bars) * np.sqrt(0.5) * daily_sigma
    log_ret = drift + shocks
    log_ret[0] = 0.0
    close = start_price * np.exp(np.cumsum(log_ret))

    open_ = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, daily_sigma * 0.25, bars))
    wiggle = np.abs(rng.normal(0, daily_sigma * 0.5, bars))
    high = np.maximum(open_, close) * (1 + wiggle)
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, daily_sigma * 0.5, bars)))

    base_volume = 2e6 + (base % 50) * 1e6
    move = np.abs(log_ret) / daily_sigma
    volume = base_volume * np.exp(rng.normal(0, 0.25, bars)) * (1 + 0.6 * move)

    df = pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume.round()},
        index=dates,
    )
    df.index.name = "Date"
    df.attrs["source"] = "simulated"
    return df


# --------------------------------------------------------------------------
# Yahoo Finance
# --------------------------------------------------------------------------
def _clean(df: pd.DataFrame) -> pd.DataFrame | None:
    if df is None or df.empty:
        return None
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        return None
    df = df[COLUMNS].dropna(subset=["Close"]).copy()
    idx = pd.to_datetime(df.index)
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_localize(None)
    df.index = idx
    df.index.name = "Date"
    df["Volume"] = df["Volume"].fillna(0)
    if len(df) < 30:
        return None
    df.attrs["source"] = "yfinance"
    return df


def _fetch_yfinance(symbols: list[str]) -> dict[str, pd.DataFrame]:
    try:
        import yfinance as yf

        raw = yf.download(
            symbols, period="2y", interval="1d", auto_adjust=True,
            group_by="ticker", progress=False, threads=True,
        )
    except Exception:
        return {}
    out = {}
    for sym in symbols:
        try:
            if isinstance(raw.columns, pd.MultiIndex):
                if sym not in raw.columns.get_level_values(0):
                    continue
                part = raw[sym]
            else:
                part = raw
            cleaned = _clean(part)
            if cleaned is not None:
                out[sym] = cleaned
        except Exception:
            continue
    return out


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------
def get_many(symbols: list[str]) -> dict[str, pd.DataFrame]:
    """History for many symbols at once (batched for Yahoo Finance)."""
    symbols = [s.upper() for s in symbols]
    source = configured_source()
    result, missing = {}, []
    for sym in symbols:
        hit = _cache_get(("hist", source, sym))
        if hit is not None:
            result[sym] = hit
        else:
            missing.append(sym)

    if missing:
        fetched = _fetch_yfinance(missing) if source == "yfinance" else {}
        for sym in missing:
            df = fetched.get(sym)
            if df is None:
                # Offline, unknown ticker or simulated mode
                if source == "yfinance" and not fetched:
                    df = simulate_history(sym)  # network down: keep the app usable
                elif source == "simulated":
                    df = simulate_history(sym)
            if df is not None:
                _cache_set(("hist", source, sym), df)
                result[sym] = df
    return result


def get_history(symbol: str) -> pd.DataFrame | None:
    return get_many([symbol]).get(symbol.upper())
