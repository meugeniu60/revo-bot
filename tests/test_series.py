import json
import math
import unittest
from concurrent.futures import Future
from unittest.mock import Mock

from revo.engine import LiveIndicators, Portfolio, Runner
from revo.graph import Edge, Graph, Strategy
from revo.indicators import Metrics, Series, fourier
from revo.market import Quote, TradeBar
from revo.rules import Context, Rule, builtins


class SeriesTests(unittest.TestCase):
    def test_generic_derivatives_and_cadence(self):
        default = Metrics(end=300, seconds=300)
        self.assertEqual(default.derivative((0, 300, 900)), 2)
        samples = Series((0, 4, 16, 36, 64), 2)
        self.assertEqual(default.derivatives(samples), (14, 2, 0))
        self.assertEqual(default.derivative(samples[::2]), 12)
        self.assertEqual(default.derivatives(samples[:2]), (2, None, None))
        with self.assertRaises(AttributeError):
            samples.seconds = 300

    def test_harmonic_units_phase_and_all_forecast_steps(self):
        # Symmetry about the window center keeps the wave orthogonal to the fitted slope.
        n = 16
        phase = -math.tau * 3 * (n - 1) / (2 * n)
        def signal(i):
            return 50 + 0.5 * i + 4 * math.cos(math.tau * 3 * i / n + phase)
        samples = Series(tuple(signal(i) for i in range(n)), 60)
        model = fourier(samples, n, 1, 21)
        self.assertEqual(len(model.harmonics), 1)
        h = model.harmonics[0]
        self.assertAlmostEqual(h.amplitude, 4)
        self.assertAlmostEqual(h.wavelength, 60 * n / 3)
        self.assertAlmostEqual(math.cos(h.phase), math.cos(phase))
        self.assertAlmostEqual(math.sin(h.phase), math.sin(phase))
        self.assertAlmostEqual(model.fitted, signal(n - 1))
        self.assertIsInstance(model.prediction, tuple)
        self.assertEqual(len(model.prediction), 21)
        self.assertEqual(model.prediction.seconds, 60)
        for step, value in enumerate(model.prediction):
            self.assertAlmostEqual(value, signal(n + step))
        even = Series((1, -1, 1, -1, 1, -1, 1, -1), 2)
        complete = fourier(even, 8, 4, 1)
        nyquist = next(h for h in complete.harmonics if h.wavelength == 4)
        self.assertLess(nyquist.amplitude, 1.01)
        self.assertAlmostEqual(complete.fitted, -1)

    def test_typed_graph_round_trip_and_forecast_chaining(self):
        rules = builtins()
        graph = Graph(interval_minutes=15)
        def node(key):
            return graph.add(rules[key], 0, 0)
        source, transform, slope, info, item, buy = map(node, (
            "volume_series", "fourier", "derivative", "harmonic_item", "series_item", "floor"
        ))
        source.settings["Interval min"] = 1
        transform.settings.update(Window=4, Harmonics=1, Horizon=3)
        def wire(a, output, b, name):
            graph.connect(Edge(a.id, output, b.id, name), rules)
        with self.assertRaisesRegex(ValueError, "port types"):
            wire(source, "Series", buy, "Minimum")
        with self.assertRaisesRegex(ValueError, "port types"):
            wire(transform, "Harmonics", slope, "Series")
        with self.assertRaises(ValueError):
            graph.connect(Edge(source.id, "", buy.id, "", True), rules)
        wire(source, "Series", transform, "Series")
        wire(transform, "Prediction", slope, "Series")
        wire(transform, "Harmonics", info, "Harmonics")
        wire(transform, "Prediction", item, "Series")
        wire(slope, "First", buy, "Minimum")
        loaded = Graph.load(json.loads(json.dumps(graph.dump())), rules)
        strategy = Strategy(loaded, rules)
        self.assertEqual(strategy.metric_intervals, {1})
        book = Portfolio()
        symbol = "X/USD"
        marks = {symbol: Quote(3, 3, 3)}
        for i in range(1, 5):
            book.complete_interval(1, i*60, {symbol: TradeBar(120*i, 1, 20)}, marks)
            book.tick(i*60, marks, strategy, lambda _: None)
            self.assertEqual(symbol in book.positions, i == 4)
        ctx = Context(symbol, 240, 3, 3, intervals={1: book.metrics[1][symbol]})
        evaluate = strategy.evaluator(ctx)
        self.assertEqual(evaluate(item.id)[1]["Value"], 840)
        self.assertEqual(evaluate(info.id)[1]["Amplitude"], 0)
        self.assertEqual(evaluate(slope.id)[1]["First"], 2)

    def test_partial_start_with_two_and_three_minute_sources(self):
        seen = []
        def check(ctx, inputs, settings, outputs):
            seen.append((tuple(inputs["Two"]), tuple(inputs["Three"])))
            return False

        rules = builtins()
        rules["both"] = Rule("both", "Both", "Buy", "", {"Two": None, "Three": None}, (), {}, check,
                             input_types={"Two": "series", "Three": "series"})
        graph = Graph(interval_minutes=5)
        buy = graph.add(rules["both"], 0, 0)
        for minutes, port in ((2, "Two"), (3, "Three")):
            source = graph.add(rules["volume_series"], 0, 0)
            source.settings["Interval min"] = minutes
            graph.connect(Edge(source.id, "Series", buy.id, port), rules)
        market = Mock()
        market.history.return_value = [(i*60, 50, i) for i in range(2, 11)]
        market.trade_bars.return_value = {i*60: {"A/USD": TradeBar(1, i, 50)} for i in range(2, 11)}
        Runner()._validate(market, Strategy(graph, rules), {"A/USD": Quote(50, 50, 50)}, 60, 600)
        self.assertEqual(seen, [((7, 11, 15, 19), (15, 24))])
        market.trade_bars.assert_not_called()
        market.history.assert_called_once_with("A/USD", 60, 600, 1, with_volume=True)

    def test_live_and_replay_mixed_intervals(self):
        results = []
        def check(ctx, inputs, settings, outputs):
            fine, coarse = inputs["Fine"], inputs["Coarse"]
            results.append((ctx.timestamp, tuple(fine), tuple(coarse), fine.seconds, coarse.seconds))
            return False

        rules = builtins()
        rules["probe"] = Rule("probe", "Probe", "Buy", "", {"Fine": None, "Coarse": None}, (), {}, check,
                              input_types={"Fine": "series", "Coarse": "series"})
        graph = Graph(interval_minutes=5)
        buy = graph.add(rules["probe"], 0, 0)
        for minutes, port in ((1, "Fine"), (0, "Coarse")):
            source = graph.add(rules["volume_series"], 0, 0)
            source.settings["Interval min"] = minutes
            graph.connect(Edge(source.id, "Series", buy.id, port), rules)
        strategy = Strategy(graph, rules)
        symbol = "A/USD"
        quotes = {symbol: Quote(50, 50, 50)}
        bars = {60*i: {symbol: TradeBar(i, i, 50)} for i in range(1, 11)}
        market = Mock()
        market.history.return_value = [(i*60, 50, i) for i in range(10, 0, -1)]
        market.trade_bars.return_value = bars
        Runner()._validate(market, strategy, quotes, 0, 600)
        self.assertEqual(results, [
            (300, (1, 2, 3, 4, 5), (15,), 60, 300),
            (600, tuple(range(1, 11)), (15, 40), 60, 300),
        ])
        market.trade_bars.assert_not_called()

        def submit(fn, start, end, seconds):
            job = Future()
            sample = sum(range(max(1, start // 60 + 1), end // 60 + 1))
            job.set_result({end: {symbol: TradeBar(sample, sample, 50)}})
            return job
        executor = Mock()
        executor.submit.side_effect = submit
        book = Portfolio()
        feed = LiveIndicators(executor, market, lambda *args: None)
        replay = results.copy()
        results.clear()
        for stamp in range(60, 601, 60):
            feed.refresh(book, strategy, stamp, quotes)
            feed.refresh(book, strategy, stamp, quotes)
            if stamp >= 300 and stamp % 300 == 0:
                book.tick(stamp, quotes, strategy, lambda _: None)
        # Live collection also sees the closed 5-minute bucket preceding startup.
        self.assertEqual([(t, f, c[-1], a, b) for t, f, c, a, b in results],
                         [(t, f, c[-1], a, b) for t, f, c, a, b in replay])


if __name__ == "__main__":
    unittest.main()
