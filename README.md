# StockTrader: a Django trading dashboard

A Django web app that ranks stocks into Top 10 lists by price change and trend,
runs five trading strategies with backtests, and lets you paper-trade with
virtual money.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Open http://127.0.0.1:8000/

Run the tests with `python manage.py test trading`.

## Data

* With `yfinance` installed (it's in requirements.txt) the app pulls ~2 years of
  daily prices from Yahoo Finance. It caches them for 10 minutes
  (`STOCK_CACHE_SECONDS`).
* Without it, or with `STOCK_DATA_SOURCE=simulated`, the app generates
  realistic simulated prices, so it still works offline. A yellow banner tells
  you when simulated data is being used.
* The search box opens any ticker.

## How the tracked stocks are chosen

The app doesn't use a fixed list. It scores a **candidate pool of ~100 large US
stocks** across all sectors (`POOL` in `trading/services/data.py`) and keeps the
**top 30**. This happens in `trading/services/universe.py`:

1. **Eligibility:** drops stocks with under 6 months of history, a price under
   $5, or average trading under $20M/day.
2. **Scoring:** applies the chosen selection method (below).
3. **Filter and backfill:** some methods only want certain stocks (e.g. trend
   following needs stocks above their 200-day average). If fewer than 30 pass,
   the best of the rest fill the list and are labelled *backfill*.
4. **Diversification:** no more than 8 stocks from one sector.

The selection is recalculated daily, or when the cache expires.

Choose the method from the **Stocks:** menu in the nav bar. Your choice is
remembered for the session. `STOCK_UNIVERSE_METHOD` sets the default.

| Group | Method | Picks stocks with… |
|---|---|---|
| Market factors | `composite` (default) | best blend of momentum, strength vs S&P 500, trend and low volatility |
| | `momentum` | highest 12-month return, skipping the last month |
| | `relative_strength` | most outperformance vs SPY over 3 and 6 months |
| | `trend` | strongest uptrends (above the 200-day, 50-day above the 200-day) |
| | `new_highs` | prices closest to their 52-week high |
| | `pullback` | long-term uptrends that are short-term oversold (low RSI) |
| | `low_volatility` | the lowest 3-month volatility (defensive) |
| | `liquidity` | the highest dollar volume traded |
| Strategy fit | `fit_<strategy>` | the best backtest Sharpe ratio for that trading strategy |
| Manual | `fixed` | the `STOCK_UNIVERSE` list in settings.py |

The **Stock selection** page (`/universe/`) shows the 30 chosen stocks with
their factor values and scores, the stocks that just missed out and why, and
the stocks that weren't eligible. The same data is available as JSON at
`/api/universe/?method=momentum`.

Settings: `STOCK_UNIVERSE_SIZE`, `STOCK_MAX_PER_SECTOR`, `STOCK_MIN_PRICE`,
`STOCK_MIN_DOLLAR_VOLUME`, and `STOCK_CANDIDATE_POOL` (to use your own pool).

To add a method, add a `Method(...)` to `FACTOR_METHODS` with a `score` function
over the factor table (and optionally a `filter`).

> "Strategy fit" chooses stocks a strategy *would have* traded well in the past.
> That is easy to overfit, so treat it as a research tool, not a forecast.

## Pages

| URL | What it shows |
|---|---|
| `/universe/` | How the 30 tracked stocks were chosen, and which stocks were left out. |
| `/` | Market breadth, highlight cards, and a **Top 10** table you can switch between: gainers, losers, best week, 1-month momentum, strongest trend, strategy consensus, unusual volume, most volatile, most oversold (RSI). Each row has a sparkline, a trend label and badges showing all five strategy signals. |
| `/stock/<SYMBOL>/` | Price chart with the strategy's indicator lines and buy/sell markers, an equity curve compared with buy-and-hold, backtest statistics, all five strategies side by side, the trade log, and a paper-trade form. |
| `/scanner/` | Backtests one strategy across every tracked stock: the 10 best stocks for it, the share that beat buy-and-hold, and fresh BUY/SELL signals from today. |
| `/portfolio/` | Paper portfolio ($100k start): holdings at average cost, unrealized and realized P&L, order entry, trade history, reset. |
| `/api/top/?rank=gainers` | The Top 10 list as JSON. |
| `/admin/` | Django admin (run `python manage.py createsuperuser` first). |

## Strategies (`trading/services/strategies.py`)

| Key | Strategy | Rule |
|---|---|---|
| `sma_crossover` | Moving Average Crossover | Long while SMA20 > SMA50 |
| `macd` | MACD Signal Cross | Long while MACD > signal line |
| `breakout` | Donchian Breakout | Buy a new 20-day high, sell a new 10-day low |
| `rsi_reversion` | RSI Mean Reversion | Buy at RSI < 30, sell at RSI > 70 |
| `bollinger` | Bollinger Band Reversion | Buy below the lower band, sell at the middle band |

To add a strategy, subclass `Strategy`, implement `positions(df)` so it returns
a 0/1 Series, and optionally `overlays(df)` for chart lines. Then add the class
to `STRATEGIES`. The dashboard, scanner, detail page and order form pick it up
automatically.

Backtest assumptions: long-only. A signal at one day's close is filled at that
close, and the position earns from the next day. Each position change costs 0.1%.
Slippage, dividends and taxes are ignored.

## Project layout

```
stocktrader/            Django project (settings, urls)
trading/
  services/
    data.py             Yahoo Finance + simulated data, caching
    indicators.py       SMA, EMA, RSI, MACD, Bollinger, Donchian
    strategies.py       Strategies + backtester
    universe.py         Dynamic selection of the 30 tracked stocks
    analytics.py        Per-stock metrics and Top-10 rankings
    portfolio.py        Paper-trade execution and valuation
  models.py             Portfolio, Trade
  views.py, urls.py, forms.py
  templates/trading/    dashboard, universe, stock_detail, scanner, portfolio
  static/trading/       style.css
  tests.py
```

> For education and paper trading only. This is not investment advice.
