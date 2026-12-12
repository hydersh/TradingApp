"""Paper-trading logic: executing orders and valuing holdings."""
from __future__ import annotations

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction

from ..models import Portfolio, Trade
from . import data

CENT = Decimal("0.01")


class TradeError(Exception):
    pass


def default_portfolio() -> Portfolio:
    cash = Decimal(str(getattr(settings, "PAPER_STARTING_CASH", 100_000))).quantize(CENT)
    portfolio, _ = Portfolio.objects.get_or_create(
        name="Paper Portfolio", defaults={"cash": cash, "starting_cash": cash}
    )
    return portfolio


def current_price(symbol: str) -> Decimal:
    df = data.get_history(symbol)
    if df is None:
        raise TradeError(f"No market data for {symbol}.")
    return Decimal(str(float(df["Close"].iloc[-1]))).quantize(Decimal("0.0001"), ROUND_HALF_UP)


def shares_held(portfolio: Portfolio, symbol: str) -> int:
    qty = 0
    for t in portfolio.trades.filter(symbol=symbol):
        qty += t.quantity if t.side == Trade.BUY else -t.quantity
    return qty


@transaction.atomic
def execute_trade(portfolio: Portfolio, symbol: str, side: str, quantity: int, strategy: str = "") -> Trade:
    symbol = symbol.upper().strip()
    if quantity <= 0:
        raise TradeError("Quantity must be at least 1.")
    portfolio = Portfolio.objects.select_for_update().get(pk=portfolio.pk)
    price = current_price(symbol)
    cost = (price * quantity).quantize(CENT, ROUND_HALF_UP)

    if side == Trade.BUY:
        if cost > portfolio.cash:
            raise TradeError(f"Not enough cash: order costs ${cost:,.2f}, you have ${portfolio.cash:,.2f}.")
        portfolio.cash -= cost
    elif side == Trade.SELL:
        held = shares_held(portfolio, symbol)
        if quantity > held:
            raise TradeError(f"You only hold {held} share(s) of {symbol}.")
        portfolio.cash += cost
    else:
        raise TradeError("Unknown order side.")

    portfolio.save(update_fields=["cash"])
    return Trade.objects.create(
        portfolio=portfolio, symbol=symbol, side=side, quantity=quantity, price=price, strategy=strategy
    )


def holdings(portfolio: Portfolio) -> tuple[list[dict], dict]:
    """Open positions using average-cost accounting, valued at latest prices."""
    lots = defaultdict(lambda: {"qty": 0, "cost": Decimal("0"), "realized": Decimal("0")})
    for t in portfolio.trades.order_by("executed_at", "id"):
        lot = lots[t.symbol]
        if t.side == Trade.BUY:
            lot["qty"] += t.quantity
            lot["cost"] += t.price * t.quantity
        else:
            avg = lot["cost"] / lot["qty"] if lot["qty"] else Decimal("0")
            lot["realized"] += (t.price - avg) * t.quantity
            lot["cost"] -= avg * t.quantity
            lot["qty"] -= t.quantity

    open_symbols = [s for s, l in lots.items() if l["qty"] > 0]
    prices = data.get_many(open_symbols) if open_symbols else {}
    rows, market_value, unrealized = [], Decimal("0"), Decimal("0")
    for sym in sorted(open_symbols):
        lot = lots[sym]
        df = prices.get(sym)
        last = Decimal(str(float(df["Close"].iloc[-1]))) if df is not None else lot["cost"] / lot["qty"]
        value = last * lot["qty"]
        pnl = value - lot["cost"]
        market_value += value
        unrealized += pnl
        rows.append({
            "symbol": sym, "name": data.company_name(sym), "quantity": lot["qty"],
            "avg_cost": lot["cost"] / lot["qty"], "price": last, "value": value,
            "pnl": pnl, "pnl_pct": float(pnl / lot["cost"] * 100) if lot["cost"] else 0.0,
        })

    total = portfolio.cash + market_value
    summary = {
        "cash": portfolio.cash,
        "market_value": market_value,
        "total_value": total,
        "unrealized": unrealized,
        "realized": sum((l["realized"] for l in lots.values()), Decimal("0")),
        "total_return_pct": float((total / portfolio.starting_cash - 1) * 100) if portfolio.starting_cash else 0.0,
    }
    for r in rows:
        r["weight"] = float(r["value"] / total * 100) if total else 0.0
    return rows, summary
