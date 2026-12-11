import math
import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

from revo.engine import Runner, ValidationPortfolio
from revo.graph import Graph, Strategy
from revo.market import Cancelled, Quote, RevolutMarket
from revo.rules import Rule, builtins
from revo.graph import Edge
from revo.validation import PLANS, ValidationSettings, ValidationProgress, calculate_profit, exchange_fee


def quotes(**prices):
    return {symbol: Quote(price, price, price) for symbol, price in prices.items()}


class ValidationTests(unittest.TestCase):
    def test_candle_only_worker_resets_gaps_and_never_fetches_live_quotes_or_trades(self):
        observations = []
        def check(ctx, inputs, settings, outputs):
            observations.append(ctx.metrics)
            return False
        rules = builtins()
        rules["probe"] = Rule("probe", "Probe", "Buy", "", {}, (), {}, check, True)
        graph = Graph(interval_minutes=1)
        graph.add(rules["probe"], 0, 0)
        market = Mock()
        market.symbols.return_value = ["A/USD"]
        market.history.return_value = [(240, 40, 4), (60, 10, 1), (120, 20, 2)]
        market.quotes.side_effect = AssertionError("Live quotes must not be used")
        market.trade_bars.side_effect = AssertionError("Trade history must not be used")
        runner = Runner(lambda cancel: market)
        runner.start(Strategy(graph, rules), (0, 240))
        runner.thread.join(3)
        self.assertEqual([m.prices for m in observations], [(10,), (10, 20), (40,)])
        self.assertEqual([m.volumes for m in observations], [(1,), (1, 2), (4,)])
        self.assertTrue(all(m.transactions == () for m in observations))
        market.quotes.assert_not_called()
        market.trade_bars.assert_not_called()
        self.assertIn(("validation_end", ("Completed", "Validation complete")), list(runner.events.queue))

    def test_transaction_input_is_unavailable_not_zero(self):
        rules = builtins()
        graph = Graph(interval_minutes=1)
        source = graph.add(rules["transactions"], 0, 0)
        buy = graph.add(rules["floor"], 0, 0)
        graph.connect(Edge(source.id, "Value", buy.id, "Minimum"), rules)
        market = Mock()
        market.history.return_value = [(60, 100, 0), (120, 100, 1)]
        runner = Runner()
        runner._validate(market, Strategy(graph, rules), ["A/USD"], 0, 120)
        book = [v for k, v in runner.events.queue if k == "validation_book"][-1]
        self.assertEqual(book["active"], 0)
        market.trade_bars.assert_not_called()

    def test_symbol_discovery_does_not_require_current_prices(self):
        market = RevolutMarket(Event())
        market.request = Mock(return_value=dict(data=[dict(symbol="A-USD", bid=None),
                                                      dict(symbol="B/USD"), dict(symbol="A-USD"),
                                                      dict(symbol="B-EUR")]))
        self.assertEqual(market.symbols(), ["A/USD", "B/USD"])

    def test_history_preserves_volume_and_completed_close_order(self):
        market = RevolutMarket(Event())
        market.request = Mock(return_value=dict(data=[
            dict(start=120000, close="30", volume="9"),
            dict(start=60000, close="20", volume="4"),
            dict(start=0, close="10", volume="0"),
        ]))
        self.assertEqual(list(market.history("A/USD", 0, 150, 1, with_volume=True)),
                         [(60, 10, 0), (120, 20, 4)])
        self.assertEqual(list(market.history("A/USD", 0, 150, 1)), [(60, 10), (120, 20)])
        market.cancel.set()
        with self.assertRaises(Cancelled):
            list(market.history("A/USD", 0, 150, 1))

    def strategy(self):
        return SimpleNamespace(metric_intervals=set(), graph=SimpleNamespace(interval_minutes=1),
                               entry=lambda ctx: [], exit=lambda ctx, exits: ctx.symbol != "C")

    def test_plan_fees_and_open_positions(self):
        settings = ValidationSettings(100, "Standard")
        book = ValidationPortfolio(settings)
        strategy = self.strategy()
        book.tick(1, quotes(A=100, B=100, C=100), strategy)
        book.tick(2, quotes(A=110, B=80, C=125), strategy)
        result = book.snapshot()
        self.assertEqual((result["active"], result["closed"]), (1, 2))
        self.assertAlmostEqual(result["realized_r"], -0.19211)
        self.assertAlmostEqual(result["unrealized_r"], 0.218875)
        cash = calculate_profit(result, settings, 100)
        self.assertAlmostEqual(cash["realized"], -19.211)
        self.assertAlmostEqual(cash["unrealized"], 21.8875)
        self.assertAlmostEqual(cash["total"], 2.6765)
        self.assertAlmostEqual(cash["buy_fees"], 7.47)
        self.assertAlmostEqual(cash["sell_fees"], 4.48)
        self.assertAlmostEqual(result["buy_fees"], cash["buy_fees"])
        self.assertAlmostEqual(result["sell_fees"], cash["sell_fees"])
        larger = calculate_profit(result, settings, 200)
        self.assertAlmostEqual(larger["total"], 14.3938422)
        self.assertNotAlmostEqual(larger["total"], 2 * cash["total"])

    def test_every_usd_bracket_and_plan(self):
        # Published minimums at each boundary; exactly $200 switches to percentage.
        rows = ((2, .99, .99, .99), (5, 1.49, .99, .99), (25, 1.99, .99, .99),
                (50, 1.99, 1.49, .99), (100, 2.49, 1.49, .99), (150, 2.99, 1.99, .99))
        for plan in PLANS:
            column = 1 if plan in ("Standard", "Plus") else 2 if plan in ("Premium", "Metal") else 3
            rate = .0149 if column == 1 else .0099 if column == 2 else .0049
            with self.subTest(plan=plan):
                self.assertEqual(exchange_fee(0, plan), 0)
                self.assertEqual(exchange_fee(1.99, plan), .995)
                for i, row in enumerate(rows):
                    boundary = row[0]
                    self.assertAlmostEqual(exchange_fee(boundary, plan), max(row[column], boundary * rate))
                    if i:
                        below = boundary - .001
                        self.assertAlmostEqual(exchange_fee(below, plan), max(rows[i - 1][column], below * rate))
                self.assertAlmostEqual(exchange_fee(199.999, plan), max(rows[-1][column], 199.999 * rate))
                self.assertAlmostEqual(exchange_fee(200, plan), 200 * rate)
                self.assertAlmostEqual(exchange_fee(1000, plan), 1000 * rate)

    def test_sell_bracket_changes_on_gains_and_losses(self):
        for risk, multiplier, buy_fee, sell_fee, profit in (
            (24, 1.2, 1.49, 1.99, 1.022),
            (26, .8, 1.99, 1.49, -8.282),
            (100, 1, 2.49, 1.99, -4.48),
            (200, 1, 2.98, 2.99, -5.97),
        ):
            with self.subTest(risk=risk, multiplier=multiplier):
                settings = ValidationSettings(risk, "Standard")
                book = ValidationPortfolio(settings)
                book.tick(1, quotes(A=100), self.strategy())
                book.tick(2, quotes(A=100 * multiplier), self.strategy())
                result = book.snapshot()
                self.assertAlmostEqual(result["buy_fees"], buy_fee)
                self.assertAlmostEqual(result["sell_fees"], sell_fee)
                self.assertAlmostEqual(result["realized_r"] * risk, profit)
                self.assertAlmostEqual(calculate_profit(result, settings, risk)["realized"], profit)

    def test_calculator_repricing_matches_a_fresh_replay(self):
        original = ValidationPortfolio(ValidationSettings(100, "Metal"))
        original.tick(1, quotes(A=100, B=100, C=100), self.strategy())
        original.tick(2, quotes(A=160, B=45, C=130), self.strategy())
        for risk in (1, 2, 24, 26, 50, 100, 200, 1000):
            settings = ValidationSettings(risk, "Metal")
            book = ValidationPortfolio(settings)
            book.tick(1, quotes(A=100, B=100, C=100), self.strategy())
            book.tick(2, quotes(A=160, B=45, C=130), self.strategy())
            actual = book.snapshot()
            scenario = calculate_profit(original.snapshot(), original.settings, risk)
            with self.subTest(risk=risk):
                self.assertAlmostEqual(scenario["realized"], actual["realized_r"] * risk)
                self.assertAlmostEqual(scenario["unrealized"], actual["unrealized_r"] * risk)
                self.assertAlmostEqual(scenario["buy_fees"], actual["buy_fees"])
                self.assertAlmostEqual(scenario["sell_fees"], actual["sell_fees"])

    def test_no_cash_budget_and_repeated_entries(self):
        book = ValidationPortfolio()
        strategy = self.strategy()
        marks = quotes(**{f"Market{i}": 100 for i in range(150)})
        book.tick(1, marks, strategy)
        self.assertEqual(book.snapshot()["active"], 150)
        book.tick(2, marks, strategy)
        self.assertEqual(book.snapshot()["closed"], 150)
        book.tick(3, marks, strategy)
        result = book.snapshot()
        self.assertEqual((result["active"], result["closed"]), (150, 150))
        cash = calculate_profit(result, book.settings, 100)
        self.assertAlmostEqual(cash["total"], -1045.5)

    def test_small_trades_apply_half_value_fee_on_each_side(self):
        book = ValidationPortfolio(ValidationSettings(1, "Ultra"))
        book.tick(1, quotes(A=100), self.strategy())
        book.tick(2, quotes(A=100), self.strategy())
        self.assertAlmostEqual(book.snapshot()["realized_r"], -0.75)

    def test_missing_symbol_keeps_last_mark_and_failed_check_is_atomic(self):
        book = ValidationPortfolio()
        strategy = self.strategy()
        book.tick(1, quotes(A=100, C=100), strategy)
        book.tick(2, quotes(C=125), strategy)
        before = book.snapshot()
        strategy.exit = Mock(side_effect=[True, ValueError("bad rule")])
        with self.assertRaisesRegex(ValueError, "bad rule"):
            book.tick(3, quotes(A=110, C=130), strategy)
        self.assertEqual(book.snapshot(), before)
        self.assertAlmostEqual(before["unrealized_r"], (1 + 1.25) * .9751 - 2)

    def test_invalid_settings_and_calculator_values(self):
        with self.assertRaisesRegex(ValueError, "plan"):
            ValidationSettings(100, "Unknown")
        for amount in (-1, math.nan, math.inf):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                exchange_fee(amount, "Standard")
        for risk in (-1, 0, math.nan, math.inf):
            with self.subTest(risk=risk), self.assertRaises(ValueError):
                ValidationSettings(risk)
            with self.subTest(risk=risk), self.assertRaises(ValueError):
                calculate_profit(ValidationPortfolio().snapshot(), ValidationSettings(), risk)
        result = dict(active=0, closed=3, closed_multipliers=[1.8] * 3, active_multipliers=[])
        with self.assertRaisesRegex(ValueError, "too large"):
            calculate_profit(result, ValidationSettings(), 1e308)

    def test_progress_is_monotonic_and_eta_accounts_for_waits(self):
        now = [0]
        events = []
        progress = ValidationProgress(lambda k, v: events.append(v), clock=lambda: now[0])
        progress.update(force=True)
        self.assertIsNone(events[-1]["eta"])
        now[0] = 10
        progress.update(0.25, "Loading")
        self.assertEqual(events[-1]["eta"], 30)
        now[0] = 20
        progress.update(0.1, "Loading trades")
        self.assertEqual(events[-1]["fraction"], 0.25)
        self.assertEqual(events[-1]["eta"], 60)
        progress.update(1, force=True)
        self.assertLess(events[-1]["fraction"], 1)

    def test_worker_failure_cancellation_and_empty_history(self):
        rules = builtins()
        graph = Graph()
        graph.add(rules["floor"], 0, 0)
        strategy = Strategy(graph, rules)
        for failure, expected in ((ValueError("offline"), "Failed"), (Cancelled(), "Cancelled"),
                                  (None, "Failed")):
            market = Mock()
            market.symbols.return_value = ["A"]
            market.history.side_effect = failure
            market.history.return_value = []
            runner = Runner(lambda cancel: market)
            runner.start(strategy, (0, 7200))
            runner.thread.join(3)
            self.assertFalse(runner.thread.is_alive())
            events = list(runner.events.queue)
            self.assertEqual([v[0] for k, v in events if k == "validation_end"], [expected])
            self.assertEqual(events[-1], ("state", "Start"))
            self.assertEqual(runner.paper.history, [])

    def test_progress_and_counters_update_before_completion(self):
        rules = builtins()
        graph = Graph()
        graph.add(rules["floor"], 0, 0)
        strategy = Strategy(graph, rules)
        market = Mock()
        market.history.side_effect = lambda symbol, start, end, interval, **kw: [(end, 100, 1)] if kw else [(end, 100)]
        runner = Runner()
        runner._validate(market, strategy, quotes(A=100), 0, 401 * 3600)
        events = list(runner.events.queue)
        books = [v for k, v in events if k == "validation_book"]
        self.assertGreaterEqual(len(books), 4)
        self.assertEqual(books[1]["active"], 1)
        fractions = [v["fraction"] for k, v in events if k == "validation_progress"]
        self.assertEqual(fractions, sorted(fractions))
        self.assertTrue(any(0 < value < 0.9 for value in fractions))

    def test_worker_preserves_last_tick_on_error_and_passes_fees(self):
        strategy = self.strategy()
        strategy.uses_metrics = False
        strategy.exit = Mock(side_effect=ValueError("bad exit"))
        market = Mock()
        market.symbols.return_value = ["A"]
        market.history.return_value = [(3600, 100), (7200, 110)]
        runner = Runner(lambda cancel: market)
        runner.start(strategy, (0, 7200), ValidationSettings(50, "Ultra"))
        runner.thread.join(3)
        events = list(runner.events.queue)
        book = [v for k, v in events if k == "validation_book"][-1]
        self.assertEqual((book["active"], book["closed"]), (1, 0))
        self.assertAlmostEqual(book["unrealized_r"], -0.99 / 50)
        self.assertEqual([v[0] for k, v in events if k == "validation_end"], ["Failed"])

    def test_metric_replay_progress_uses_whole_run_duration(self):
        strategy = self.strategy()
        strategy.metric_intervals = {1}
        strategy.uses_metrics = True
        market = Mock()
        market.history.side_effect = lambda symbol, start, end, interval, **kw: [(end, 100, 1)] if kw else [(end, 100)]
        market.trade_bars.return_value = {}
        runner = Runner()
        runner._validate(market, strategy, quotes(A=100), 0, 600 * 60)
        fractions = [v["fraction"] for k, v in runner.events.queue if k == "validation_progress"]
        self.assertTrue(any(abs(value - 2 / 3) < 1e-8 for value in fractions))
        books = [v for k, v in runner.events.queue if k == "validation_book"]
        self.assertNotIn("closed_multipliers", books[1])
        self.assertIn("closed_multipliers", books[-1])

    def test_cancellation_during_final_download_does_not_complete(self):
        market = Mock()
        market.symbols.return_value = ["A"]
        runner = Runner(lambda cancel: market)

        def history(*args):
            runner.cancel.set()
            return [(3600, 100)]

        market.history.side_effect = history
        strategy = self.strategy()
        strategy.uses_metrics = False
        runner.start(strategy, (0, 7200))
        runner.thread.join(3)
        events = list(runner.events.queue)
        self.assertEqual([v[0] for k, v in events if k == "validation_end"], ["Cancelled"])

    def test_trade_paging_publishes_progress_without_losing_trades(self):
        market = RevolutMarket(Event())
        market.progress = Mock()
        market.request = Mock(side_effect=[
            dict(data=[], metadata={"next_cursor": "next"}),
            dict(data=[], metadata={}),
        ])
        self.assertEqual(market.trade_bars(0, 60, 60), {})
        self.assertEqual(market.progress.call_count, 2)
        self.assertIn("2 pages", market.progress.call_args.args[0])
