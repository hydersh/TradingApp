"""Trading strategies and a simple long-only backtester.

Each strategy turns a price history into a position series (1 = long, 0 = flat).
Trades are filled at the *next* bar's close to avoid look-ahead bias, and a
per-trade cost is charged on every position change.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import indicators as ind

TRADING_DAYS = 252


class Strategy:
    key = ""
    short = ""
    name = ""
    description = ""
    params: dict = {}

    def __init__(self, **overrides):
        self.params = {**self.params, **overrides}

    def positions(self, df: pd.DataFrame) -> pd.Series:  # pragma: no cover
        raise NotImplementedError

    def overlays(self, df: pd.DataFrame) -> dict[str, pd.Series]:
        """Indicator lines to draw on the price chart."""
        return {}

    @staticmethod
    def _state_machine(enter: pd.Series, exit_: pd.Series) -> pd.Series:
        """Go long on `enter`, go flat on `exit_`, otherwise keep state."""
        pos = np.zeros(len(enter), dtype=int)
        holding = 0
        e, x = enter.fillna(False).to_numpy(), exit_.fillna(False).to_numpy()
        for i in range(len(pos)):
            if holding == 0 and e[i]:
                holding = 1
            elif holding == 1 and x[i]:
                holding = 0
            pos[i] = holding
        return pd.Series(pos, index=enter.index)


class SMACrossover(Strategy):
    key = "sma_crossover"
    short = "MA"
    name = "Moving Average Crossover"
    description = "Long while the fast SMA is above the slow SMA (trend following)."
    params = {"fast": 20, "slow": 50}

    def positions(self, df):
        fast = ind.sma(df["Close"], self.params["fast"])
        slow = ind.sma(df["Close"], self.params["slow"])
        return (fast > slow).astype(int)

    def overlays(self, df):
        return {
            f"SMA {self.params['fast']}": ind.sma(df["Close"], self.params["fast"]),
            f"SMA {self.params['slow']}": ind.sma(df["Close"], self.params["slow"]),
        }


class RSIMeanReversion(Strategy):
    key = "rsi_reversion"
    short = "RSI"
    name = "RSI Mean Reversion"
    description = "Buy when RSI drops below the oversold level, sell when it rises above overbought."
    params = {"period": 14, "oversold": 30, "overbought": 70}

    def positions(self, df):
        r = ind.rsi(df["Close"], self.params["period"])
        return self._state_machine(r < self.params["oversold"], r > self.params["overbought"])


class MACDStrategy(Strategy):
    key = "macd"
    short = "MACD"
    name = "MACD Signal Cross"
    description = "Long while the MACD line is above its signal line (momentum)."
    params = {"fast": 12, "slow": 26, "signal": 9}

    def positions(self, df):
        line, sig, _ = ind.macd(df["Close"], self.params["fast"], self.params["slow"], self.params["signal"])
        pos = (line > sig).astype(int)
        pos.iloc[: self.params["slow"]] = 0  # warm-up period
        return pos


class BollingerReversion(Strategy):
    key = "bollinger"
    short = "BB"
    name = "Bollinger Band Reversion"
    description = "Buy a close below the lower band, sell once price returns to the middle band."
    params = {"window": 20, "num_std": 2.0}

    def positions(self, df):
        lower, mid, _ = ind.bollinger(df["Close"], self.params["window"], self.params["num_std"])
        close = df["Close"]
        return self._state_machine(close < lower, close >= mid)

    def overlays(self, df):
        lower, mid, upper = ind.bollinger(df["Close"], self.params["window"], self.params["num_std"])
        return {"Upper band": upper, "Middle band": mid, "Lower band": lower}


class DonchianBreakout(Strategy):
    key = "breakout"
    short = "BO"
    name = "Donchian Breakout"
    description = "Buy a new 20-day high, sell on a new 10-day low (turtle-style momentum)."
    params = {"entry": 20, "exit": 10}

    def positions(self, df):
        upper, lower = ind.donchian(df["High"], df["Low"], self.params["entry"], self.params["exit"])
        close = df["Close"]
        return self._state_machine(close > upper, close < lower)

    def overlays(self, df):
        upper, lower = ind.donchian(df["High"], df["Low"], self.params["entry"], self.params["exit"])
        return {f"{self.params['entry']}-day high": upper, f"{self.params['exit']}-day low": lower}


STRATEGIES: dict[str, type[Strategy]] = {
    cls.key: cls for cls in (SMACrossover, MACDStrategy, DonchianBreakout, RSIMeanReversion, BollingerReversion)
}


def get_strategy(key: str) -> Strategy:
    return STRATEGIES.get(key, SMACrossover)()


# --------------------------------------------------------------------------
# Backtesting
# --------------------------------------------------------------------------
@dataclass
class BacktestResult:
    strategy_key: str
    strategy_name: str
    total_return: float
    buy_hold_return: float
    cagr: float
    sharpe: float
    max_drawdown: float
    win_rate: float | None
    num_trades: int
    exposure: float
    signal: str            # BUY / SELL (fired on the latest bar) or LONG / FLAT
    days_in_state: int
    equity: pd.Series = field(repr=False)
    buy_hold: pd.Series = field(repr=False)
    trades: list = field(default_factory=list, repr=False)

    @property
    def beat_market(self) -> bool:
        return self.total_return > self.buy_hold_return


def backtest(df: pd.DataFrame, strategy: Strategy, initial_capital: float = 10_000.0,
             cost_per_trade: float = 0.001) -> BacktestResult:
    close = df["Close"].astype(float)
    pos = strategy.positions(df).reindex(close.index).fillna(0).astype(int)

    held = pos.shift(1).fillna(0)                # decided at close t, earns return of t+1
    changes = held.diff().abs().fillna(held.abs())
    rets = close.pct_change().fillna(0)
    strat_rets = held * rets - changes * cost_per_trade

    equity = initial_capital * (1 + strat_rets).cumprod()
    buy_hold = initial_capital * close / close.iloc[0]

    years = max(len(close) / TRADING_DAYS, 1 / TRADING_DAYS)
    total = equity.iloc[-1] / initial_capital - 1
    cagr = (equity.iloc[-1] / initial_capital) ** (1 / years) - 1 if equity.iloc[-1] > 0 else -1.0
    std = strat_rets.std()
    sharpe = float(strat_rets.mean() / std * np.sqrt(TRADING_DAYS)) if std > 0 else 0.0
    max_dd = float((equity / equity.cummax() - 1).min())

    trades = _extract_trades(close, held)
    closed = [t for t in trades if not t["open"]]
    win_rate = sum(t["return_pct"] > 0 for t in closed) / len(closed) * 100 if closed else None

    # Current signal: did the position change on the most recent bar?
    last, prev = int(pos.iloc[-1]), int(pos.iloc[-2]) if len(pos) > 1 else 0
    if last == 1 and prev == 0:
        signal = "BUY"
    elif last == 0 and prev == 1:
        signal = "SELL"
    else:
        signal = "LONG" if last == 1 else "FLAT"
    flips = pos.ne(pos.shift()).cumsum()
    days_in_state = int((flips == flips.iloc[-1]).sum())

    return BacktestResult(
        strategy_key=strategy.key, strategy_name=strategy.name,
        total_return=total * 100, buy_hold_return=(buy_hold.iloc[-1] / initial_capital - 1) * 100,
        cagr=cagr * 100, sharpe=sharpe, max_drawdown=max_dd * 100,
        win_rate=win_rate, num_trades=len(trades), exposure=float(held.mean() * 100),
        signal=signal, days_in_state=days_in_state,
        equity=equity, buy_hold=buy_hold, trades=trades,
    )


def _extract_trades(close: pd.Series, held: pd.Series) -> list[dict]:
    trades, entry = [], None
    h = held.to_numpy()
    for i in range(1, len(h)):
        if h[i] == 1 and h[i - 1] == 0:
            entry = i - 1  # signal bar's close is the entry price
        elif h[i] == 0 and h[i - 1] == 1 and entry is not None:
            trades.append(_trade(close, entry, i - 1, False))
            entry = None
    if entry is not None:
        trades.append(_trade(close, entry, len(h) - 1, True))
    return trades


def _trade(close, i_in, i_out, is_open):
    p_in, p_out = float(close.iloc[i_in]), float(close.iloc[i_out])
    return {
        "entry_date": close.index[i_in].date(), "entry_price": p_in,
        "exit_date": None if is_open else close.index[i_out].date(),
        "exit_price": p_out, "return_pct": (p_out / p_in - 1) * 100,
        "bars": i_out - i_in, "open": is_open,
    }


def signal_markers(df: pd.DataFrame, strategy: Strategy) -> tuple[list, list]:
    """(buy_points, sell_points) as lists of (date, price) where signals fired."""
    pos = strategy.positions(df).reindex(df.index).fillna(0).astype(int)
    diff = pos.diff().fillna(pos)
    close = df["Close"]
    buys = [(d, float(close[d])) for d in diff.index[diff > 0]]
    sells = [(d, float(close[d])) for d in diff.index[diff < 0]]
    return buys, sells
