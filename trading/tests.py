from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Trade
from .services import analytics, data, universe
from .services import portfolio as paper
from .services.strategies import STRATEGIES, backtest


@override_settings(STOCK_DATA_SOURCE="simulated")
class ServiceTests(TestCase):
    def setUp(self):
        data.clear_cache()

    def test_simulated_history_shape(self):
        df = data.get_history("AAPL")
        self.assertEqual(list(df.columns), data.COLUMNS)
        self.assertGreater(len(df), 250)
        self.assertTrue((df["High"] >= df["Low"]).all())

    def test_every_strategy_backtests(self):
        df = data.get_history("MSFT")
        for cls in STRATEGIES.values():
            r = backtest(df, cls())
            self.assertIn(r.signal, {"BUY", "SELL", "LONG", "FLAT"})
            self.assertLessEqual(r.max_drawdown, 0)

    def test_top_ten_rankings(self):
        rows = analytics.market_snapshot()
        for key, (_, metric, desc, _) in analytics.RANKINGS.items():
            top = analytics.top_n(rows, key)
            self.assertLessEqual(len(top), 10)
            values = [r[metric] for r in top]
            self.assertEqual(values, sorted(values, reverse=desc))


@override_settings(STOCK_DATA_SOURCE="simulated")
class UniverseTests(TestCase):
    def setUp(self):
        data.clear_cache()

    def test_every_method_picks_thirty(self):
        for key in universe.METHODS:
            sel = universe.select(key)
            self.assertEqual(len(sel["symbols"]), 30, key)
            self.assertEqual(len(set(sel["symbols"])), 30, key)

    @override_settings(STOCK_MAX_PER_SECTOR=3)
    def test_sector_cap(self):
        sel = universe.select("momentum")
        counts = {}
        for s in sel["symbols"]:
            counts[data.sector(s)] = counts.get(data.sector(s), 0) + 1
        self.assertLessEqual(max(counts.values()), 3)

    def test_selection_is_ranked_by_score(self):
        rows = [r for r in universe.select("low_volatility")["rows"] if r["selected"]]
        vols = [r["vol_3m"] for r in rows]
        self.assertEqual(vols, sorted(vols))

    def test_switching_method_is_remembered(self):
        self.client.get(reverse("trading:dashboard") + "?universe=momentum")
        self.assertEqual(self.client.session["universe_method"], "momentum")
        res = self.client.get(reverse("trading:universe"))
        self.assertEqual(res.context["method"].key, "momentum")


@override_settings(STOCK_DATA_SOURCE="simulated")
class PaperTradingTests(TestCase):
    def test_buy_then_sell(self):
        p = paper.default_portfolio()
        paper.execute_trade(p, "AAPL", Trade.BUY, 5)
        self.assertEqual(paper.shares_held(p, "AAPL"), 5)
        with self.assertRaises(paper.TradeError):
            paper.execute_trade(p, "AAPL", Trade.SELL, 6)
        paper.execute_trade(p, "AAPL", Trade.SELL, 5)
        p.refresh_from_db()
        self.assertEqual(p.cash, Decimal("100000.00"))

    def test_insufficient_cash(self):
        p = paper.default_portfolio()
        with self.assertRaises(paper.TradeError):
            paper.execute_trade(p, "AAPL", Trade.BUY, 10_000_000)


@override_settings(STOCK_DATA_SOURCE="simulated")
class ViewTests(TestCase):
    def test_pages_render(self):
        for url in [
            reverse("trading:dashboard"),
            reverse("trading:dashboard") + "?rank=trend",
            reverse("trading:stock", args=["AAPL"]) + "?strategy=bollinger",
            reverse("trading:scanner") + "?strategy=macd",
            reverse("trading:portfolio"),
            reverse("trading:universe") + "?universe=trend",
            reverse("trading:universe") + "?universe=fit_macd",
            reverse("trading:universe") + "?universe=fixed",
            reverse("trading:dashboard") + "?universe=pullback&rank=volume",
        ]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_api(self):
        res = self.client.get(reverse("trading:api_top") + "?rank=losers").json()
        self.assertEqual(len(res["results"]), 10)
        res = self.client.get(reverse("trading:api_universe") + "?method=momentum").json()
        self.assertEqual(len(res["symbols"]), 30)

    def test_order_flow(self):
        res = self.client.post(reverse("trading:portfolio"), {"symbol": "nvda", "side": "BUY", "quantity": 3})
        self.assertRedirects(res, reverse("trading:portfolio"))
        self.assertEqual(Trade.objects.get().symbol, "NVDA")
