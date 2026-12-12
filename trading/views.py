import math

from django import forms as dj_forms
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import TradeForm, clean_symbol
from .models import Trade
from .services import analytics, data, universe
from .services import portfolio as paper
from .services.strategies import STRATEGIES, backtest, get_strategy, signal_markers


def _clean(values):
    """Floats -> JSON-safe (NaN/inf become null)."""
    out = []
    for v in values:
        v = float(v)
        out.append(None if math.isnan(v) or math.isinf(v) else round(v, 4))
    return out


def dashboard(request):
    ranking = request.GET.get("rank", "gainers")
    if ranking not in analytics.RANKINGS:
        ranking = "gainers"
    label, metric, _, help_text = analytics.RANKINGS[ranking]

    method = universe.method_from_request(request)
    selection = universe.select(method)
    rows = analytics.market_snapshot(selection["symbols"])
    top = analytics.top_n(rows, ranking, 10)
    highlights = [
        ("Top gainer", analytics.top_n(rows, "gainers", 1), "change_1d"),
        ("Top loser", analytics.top_n(rows, "losers", 1), "change_1d"),
        ("Strongest trend", analytics.top_n(rows, "trend", 1), "trend_score"),
        ("Best momentum", analytics.top_n(rows, "momentum", 1), "change_21d"),
    ]
    return render(request, "trading/dashboard.html", {
        "ranking": ranking,
        "ranking_label": label,
        "ranking_metric": metric,
        "ranking_help": help_text,
        "rankings": [(k, v[0]) for k, v in analytics.RANKINGS.items()],
        "top": top,
        "highlights": [(t, r[0], m) for t, r, m in highlights if r],
        "summary": analytics.market_summary(rows),
        "strategies": STRATEGIES,
        "selection": selection,
    })


def stock_detail(request, symbol):
    try:
        symbol = clean_symbol(symbol)
    except dj_forms.ValidationError:
        raise Http404("Invalid symbol")
    df = data.get_history(symbol)
    if df is None:
        raise Http404(f"No data found for {symbol}")

    metrics = analytics.compute_metrics(symbol, df, with_strategies=False)
    results = [backtest(df, cls()) for cls in STRATEGIES.values()]

    selected_key = request.GET.get("strategy", "sma_crossover")
    if selected_key not in STRATEGIES:
        selected_key = "sma_crossover"
    strategy = get_strategy(selected_key)
    selected = next(r for r in results if r.strategy_key == selected_key)

    buys, sells = signal_markers(df, strategy)
    chart = {
        "dates": [d.strftime("%Y-%m-%d") for d in df.index],
        "close": _clean(df["Close"]),
        "volume": _clean(df["Volume"]),
        "overlays": {name: _clean(s) for name, s in strategy.overlays(df).items()},
        "buys": [{"x": d.strftime("%Y-%m-%d"), "y": round(p, 4)} for d, p in buys],
        "sells": [{"x": d.strftime("%Y-%m-%d"), "y": round(p, 4)} for d, p in sells],
        "equity": _clean(selected.equity),
        "buy_hold": _clean(selected.buy_hold),
        "strategy_name": strategy.name,
    }

    portfolio = paper.default_portfolio()
    return render(request, "trading/stock_detail.html", {
        "m": metrics,
        "results": results,
        "selected": selected,
        "strategy": strategy,
        "strategies": STRATEGIES,
        "chart": chart,
        "trades": list(reversed(selected.trades))[:15],
        "held": paper.shares_held(portfolio, symbol),
        "cash": portfolio.cash,
        "form": TradeForm(initial={"symbol": symbol, "quantity": 10, "strategy": selected_key}),
    })


def scanner(request):
    key = request.GET.get("strategy", "sma_crossover")
    if key not in STRATEGIES:
        key = "sma_crossover"
    selection = universe.select(universe.method_from_request(request))
    rows = analytics.strategy_scan(key, selection["symbols"])
    results = [r["result"] for r in rows]
    n = len(results) or 1
    return render(request, "trading/scanner.html", {
        "strategy_key": key,
        "strategy": STRATEGIES[key](),
        "strategies": STRATEGIES,
        "rows": rows[:10],
        "fresh_signals": [r for r in rows if r["result"].signal in ("BUY", "SELL")],
        "selection": selection,
        "stats": {
            "avg_return": sum(r.total_return for r in results) / n,
            "avg_buy_hold": sum(r.buy_hold_return for r in results) / n,
            "beat_pct": sum(r.beat_market for r in results) / n * 100,
            "long_now": sum(r.signal in ("BUY", "LONG") for r in results),
            "count": len(results),
        },
    })


def portfolio_view(request):
    portfolio = paper.default_portfolio()
    if request.method == "POST":
        form = TradeForm(request.POST)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                trade = paper.execute_trade(portfolio, cd["symbol"], cd["side"], cd["quantity"], cd["strategy"])
                messages.success(request, f"Filled: {trade.get_side_display()} {trade.quantity} "
                                          f"{trade.symbol} @ ${trade.price:,.2f}")
            except paper.TradeError as exc:
                messages.error(request, str(exc))
        else:
            for errors in form.errors.values():
                for e in errors:
                    messages.error(request, e)
        nxt = request.POST.get("next", "")
        if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
            return redirect(nxt)
        return redirect("trading:portfolio")

    rows, summary = paper.holdings(portfolio)
    return render(request, "trading/portfolio.html", {
        "portfolio": portfolio,
        "holdings": rows,
        "summary": summary,
        "recent_trades": portfolio.trades.all()[:25],
        "form": TradeForm(initial={"quantity": 10}),
        "universe": universe.symbols_for(universe.method_from_request(request)),
    })


@require_POST
def reset_portfolio(request):
    portfolio = paper.default_portfolio()
    portfolio.trades.all().delete()
    portfolio.cash = portfolio.starting_cash
    portfolio.save(update_fields=["cash"])
    messages.info(request, "Paper portfolio reset.")
    return redirect("trading:portfolio")


def search(request):
    q = request.GET.get("q", "")
    try:
        return redirect("trading:stock", symbol=clean_symbol(q))
    except dj_forms.ValidationError:
        messages.error(request, "Enter a ticker symbol such as AAPL.")
        return redirect("trading:dashboard")


def api_top(request):
    ranking = request.GET.get("rank", "gainers")
    if ranking not in analytics.RANKINGS:
        return JsonResponse({"error": f"Unknown rank. Use one of: {', '.join(analytics.RANKINGS)}"}, status=400)
    method = request.GET.get("universe") or universe.method_from_request(request)
    if method not in universe.METHODS:
        return JsonResponse({"error": f"Unknown universe. Use one of: {', '.join(universe.METHODS)}"}, status=400)
    selection = universe.select(method)
    rows = analytics.top_n(analytics.market_snapshot(selection["symbols"]), ranking, 10)
    keys = ["symbol", "name", "price", "change_1d", "change_5d", "change_21d", "rsi",
            "volatility", "volume_ratio", "trend", "trend_score", "bullish_count", "signals"]
    return JsonResponse({
        "ranking": ranking,
        "label": analytics.RANKINGS[ranking][0],
        "universe": method,
        "universe_symbols": selection["symbols"],
        "results": [{k: r.get(k) for k in keys} for r in rows],
        "detail_url_template": reverse("trading:stock", args=["SYMBOL"]),
    })


def universe_view(request):
    method = universe.method_from_request(request)
    selection = universe.select(method)
    rows = selection["rows"]
    return render(request, "trading/universe.html", {
        "selection": selection,
        "method": selection["method"],
        "chosen": [r for r in rows if r["selected"]],
        "runners_up": [r for r in rows if not r["selected"] and r["rank"]][:15],
        "excluded": [r for r in rows if r["rank"] is None],
        "size": universe.settings_size(),
        "max_per_sector": data._setting("STOCK_MAX_PER_SECTOR", 8),
    })


def api_universe(request):
    method = request.GET.get("method", universe.DEFAULT_METHOD)
    if method not in universe.METHODS:
        return JsonResponse({"error": f"Unknown method. Use one of: {', '.join(universe.METHODS)}"}, status=400)
    sel = universe.select(method)
    keep = ["symbol", "name", "sector", "rank", "score", "selected", "backfill", "excluded_reason",
            "price", "mom_12_1", "rs_6m", "ret_3m", "vol_3m", "above_sma200", "rsi", "near_high", "dollar_volume"]
    return JsonResponse({
        "method": sel["method"].key,
        "name": sel["method"].name,
        "description": sel["method"].description,
        "symbols": sel["symbols"],
        "candidates": [{k: r.get(k) for k in keep} for r in sel["rows"]],
    })
