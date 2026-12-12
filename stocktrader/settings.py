"""Django settings for the stocktrader project."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "trading",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "stocktrader.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "trading.context_processors.market_context",
            ],
        },
    },
]

WSGI_APPLICATION = "stocktrader.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/Toronto"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Trading app settings
# ---------------------------------------------------------------------------
# "auto" = live Yahoo Finance data if yfinance is installed, otherwise simulated
STOCK_DATA_SOURCE = os.environ.get("STOCK_DATA_SOURCE", "auto")
STOCK_CACHE_SECONDS = int(os.environ.get("STOCK_CACHE_SECONDS", "600"))
# --- Dynamic stock selection (trading/services/universe.py) ---
# How the tracked stocks are picked from the candidate pool. Users can switch it
# from the "Stocks:" menu in the nav bar. Options: composite, momentum,
# relative_strength, trend, new_highs, pullback, low_volatility, liquidity,
# fit_sma_crossover, fit_macd, fit_breakout, fit_rsi_reversion, fit_bollinger, fixed
STOCK_UNIVERSE_METHOD = os.environ.get("STOCK_UNIVERSE_METHOD", "composite")
STOCK_UNIVERSE_SIZE = 30           # how many stocks to keep
STOCK_MAX_PER_SECTOR = 8           # diversification cap (0 = no cap)
STOCK_MIN_PRICE = 5                # skip stocks priced below this
STOCK_MIN_DOLLAR_VOLUME = 20_000_000  # skip stocks trading < $20M/day on average
# STOCK_CANDIDATE_POOL = [...]     # uncomment to replace the built-in ~100-stock pool

# The fixed list, used when the method is "fixed"
STOCK_UNIVERSE = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "JPM", "V",
    "MA", "UNH", "XOM", "JNJ", "WMT", "PG", "HD", "COST", "NFLX", "AMD",
    "CRM", "ORCL", "ADBE", "KO", "PEP", "BAC", "DIS", "INTC", "CSCO", "PFE",
]
PAPER_STARTING_CASH = 100_000
