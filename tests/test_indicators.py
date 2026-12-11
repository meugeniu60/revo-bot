import math
import tempfile
import unittest
from concurrent.futures import Future
from pathlib import Path
from threading import Event
from unittest.mock import Mock

from revo.engine import LiveIndicators, Portfolio, Runner
from revo.graph import Edge, Graph, Strategy
from revo.indicators import MetricUnavailable, Metrics
from revo.ledger import PaperLedger
from revo.market import Quote, RevolutMarket, TradeBar
from revo.rules import Context, Rule, builtins


class IndicatorTests(unittest.TestCase):
    def test_derivatives_and_coverage(self):
        m = Metrics()
        for i in range(1, 5):
            m = m.advance(2 * i, 2, (2 * i) ** 3, 2 * i ** 2, 4 * i ** 2)
        self.assertEqual(m.derivatives("price"), (148, 36, 6))
        self.assertEqual(m.derivatives("volume"), (16, 3.5, 0.5))
        self.assertEqual(m.derivatives("transactions"), (32, 7, 1))
        empty = m.advance(10, 2, None, 0, 0)
        self.assertEqual(empty.derivative("price"), 0)
        self.assertEqual(empty.derivative("transactions"), 0)
        gap = empty.advance(14, 2, None, 0, 0)
        self.assertEqual(gap.derivatives("price"), (None, None, None))
        self.assertEqual(gap.derivatives("volume"), (0, None, None))
        with self.assertRaises(MetricUnavailable):
            gap.derivative("transactions", 3)

    def test_fourier_walk_forward_and_carry_forward_baseline(self):
        def price(i):
            return 100 + 2 * i + 4 * math.cos(math.tau * 2 * (i - 15.5) / 32)

        m = Metrics()
        for i in range(32):
            m = m.advance(i + 1, 1, price(i), 1, 1)
        fitted, predicted = m.fourier()
        self.assertAlmostEqual(fitted, price(31))
        self.assertAlmostEqual(predicted, price(32))
        self.assertLess(abs(predicted - price(32)), abs(price(31) - price(32)))
        self.assertAlmostEqual(m.fourier(horizon=5)[1], price(36))
        with self.assertRaises(ValueError):
            m.fourier(harmonics=17)
        with self.assertRaises(MetricUnavailable):
            m.fourier(window=33)
        arbitrary = Metrics(prices=(20, 2, 9, 3, 1, 8))
        self.assertAlmostEqual(arbitrary.fourier(6, 3, 1)[0], 8)

    def test_paginated_trade_bars(self):
        market = RevolutMarket(Event())
        market.region = "EEA"
        def trade(i, ms, price, region="EEA"):
            return dict(id=str(i), symbol="A-USD", timestamp=ms, price=price,
                        quantity="1.5", region=region)
        a, b = trade(1, 59999, 2), trade(2, 60000, 3)
        market.request = Mock(side_effect=[
            dict(data=[b, a], metadata={"next_cursor": "more"}),
            dict(data=[a, trade(3, 59998, 1), trade(4, 60000, 7, "UK"), trade(5, 120000, 6)],
                 metadata={"next_cursor": ""}),
        ])
        bars = market.trade_bars(0, 120, 60)
        first = bars[60]["A/USD"]
        self.assertEqual((first.count, first.volume, first.close), (2, 3, 2))
        self.assertEqual(bars[120]["A/USD"].count, 1)
        self.assertEqual(market.request.call_args.kwargs["cursor"], "more")
        market.request = Mock(return_value=dict(data=[a], metadata={"next_cursor": "stuck"}))
        with self.assertRaisesRegex(ValueError, "Repeated cursor"):
            market.trade_bars(0, 120, 60)

    def test_graph_partial_readiness_and_fallback(self):
        rules = builtins()
        graph = Graph(interval_minutes=1)
        source, floor = [graph.add(rules[k], 0, 0) for k in ("price_derivatives", "floor")]
        graph.connect(Edge(source.id, "First", floor.id, "Minimum"), rules)
        strategy = Strategy(graph, rules)
        m = Metrics().advance(60, 60, 5, 2, 2).advance(120, 60, 8, 2, 2)
        ctx = Context("A/USD", 120, 8, 5, metrics=m)
        self.assertEqual(strategy.entry(ctx), [])
        graph.edges.clear()
        graph.connect(Edge(source.id, "Third", floor.id, "Minimum"), rules)
        self.assertIsNone(Strategy(graph, rules).entry(ctx))
        graph.add(rules["floor"], 0, 0)
        self.assertEqual(Strategy(graph, rules).entry(ctx), [])
        self.assertEqual(Graph.load(graph.dump(), rules).interval_minutes, 1)
        graph.edges.clear()
        self.assertFalse(Strategy(graph, rules).uses_metrics)

    def test_fourier_wire_and_frozen_custom_exit_interval(self):
        def exit_on_volume(ctx, inputs, settings, outputs):
            return ctx.metrics.derivative("volume") >= 1

        rules = builtins()
        rules["active_exit"] = Rule("active_exit", "Volume exit", "Sell", "", {}, (), {}, exit_on_volume, True)
        graph = Graph(interval_minutes=1)
        source, floor, sell = [graph.add(rules[k], 0, 0) for k in ("fourier_price", "floor", "active_exit")]
        source.settings.update(Window=4, Harmonics=1)
        graph.connect(Edge(source.id, "Prediction", floor.id, "Minimum"), rules)
        graph.connect(Edge(floor.id, "", sell.id, "", True), rules)
        strategy = Strategy(graph, rules)
        book = Portfolio()
        symbol = "A/USD"
        marks = {symbol: Quote(20, 20, 20)}
        for i in range(1, 5):
            book.complete_interval(1, i * 60, {symbol: TradeBar(2, 1, 10 + i)}, marks)
            book.tick(i * 60, marks, strategy, lambda _: None)
            self.assertEqual(symbol in book.positions, i == 4)
        other = Graph(interval_minutes=15)
        other.add(rules["floor"], 0, 0)
        book.complete_interval(1, 300, {symbol: TradeBar(60, 2, 20)}, marks)
        book.tick(300, marks, Strategy(other, rules), lambda _: None)
        self.assertNotIn(symbol, book.positions)
        self.assertEqual(book.fills, 2)

    def test_live_and_replay_expose_same_completed_metrics(self):
        observations = []
        def check(ctx, inputs, settings, outputs):
            observations.append((ctx.timestamp, ctx.metrics.derivatives("price"),
                                 ctx.metrics.derivatives("transactions")))
            return False

        rules = builtins()
        rules["probe"] = Rule("probe", "Probe", "Buy", "", {}, (), {}, check, True)
        graph = Graph(interval_minutes=1)
        graph.add(rules["probe"], 0, 0)
        strategy = Strategy(graph, rules)
        quotes = {"A/USD": Quote(100, 100, 100)}
        bars = {60: {"A/USD": TradeBar(2, 1, 99)}, 120: {"A/USD": TradeBar(4, 2, 105)}}
        market = Mock()
        market.history.return_value = [(120, 105, 4), (60, 99, 2), (180, 105, 0)]
        market.trade_bars.return_value = bars
        Runner()._validate(market, strategy, quotes, 0, 180)
        replay = observations.copy()
        self.assertEqual(replay[0][1], (None, None, None))
        self.assertAlmostEqual(replay[1][1][0], 0.1)
        self.assertEqual(replay[2][1][0], 0)
        observations.clear()
        executor = Mock()
        futures = [Future() for _ in range(3)]
        executor.submit.side_effect = futures
        feed = LiveIndicators(executor, market, lambda *args: None)
        book = Portfolio()
        for end, job in zip((60, 120, 180), futures):
            feed.refresh(book, strategy, end, quotes)
            book.tick(end, quotes, strategy, lambda _: None)
            self.assertEqual(observations.pop()[1], (None, None, None))
            job.set_result(bars)
            feed.refresh(book, strategy, end, quotes)
            book.tick(end, quotes, strategy, lambda _: None)
        self.assertEqual([row[:2] for row in observations], [row[:2] for row in replay])
        self.assertTrue(all(row[2] == (None, None, None) for row in replay))
        market.trade_bars.assert_not_called()
        with tempfile.TemporaryDirectory() as folder:
            ledger = PaperLedger(Path(folder) / "account.sqlite3")
            ledger.load(rules)
            ledger.save(book)
            self.assertEqual(ledger.load(rules).metrics, book.metrics)


if __name__ == "__main__":
    unittest.main()
