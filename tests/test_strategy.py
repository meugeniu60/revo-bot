import tempfile
import unittest
from pathlib import Path

from revo.engine import Portfolio, Runner
from revo.graph import Edge, Graph, Strategy
from revo.ledger import PaperLedger
from revo.market import Quote
from revo.rules import Context, builtins, create_rule, load_rules
from revo.ui.dialogs import period_range


class StrategyTests(unittest.TestCase):
    def setUp(self):
        self.rules = builtins()
        self.graph = Graph()

    def add(self, key):
        return self.graph.add(self.rules[key], 0, 0)

    def flow(self, a, b):
        self.graph.connect(Edge(a.id, "", b.id, "", True), self.rules)

    def test_numeric_and_execution_chains_and_frozen_parameters(self):
        a, b, low, high, loss, profit = [
            self.add(k) for k in ("add", "multiply", "floor", "ceiling", "loss", "profit")
        ]
        a.values.update(A=2, B=3)
        b.values["B"] = 4
        self.graph.connect(Edge(a.id, "Result", b.id, "A"), self.rules)
        self.graph.connect(Edge(b.id, "Result", low.id, "Minimum"), self.rules)
        self.flow(low, high)
        self.flow(high, loss)
        self.flow(loss, profit)
        strategy = Strategy(self.graph, self.rules)
        a.values["A"] = 200

        def ctx(price):
            return Context("BTC/USD", 1, price, price, 50)

        exits = strategy.entry(ctx(50))
        self.assertEqual(exits, [loss.id, profit.id])
        self.assertIsNone(strategy.entry(ctx(19)))
        self.assertIsNone(strategy.entry(ctx(101)))
        self.assertTrue(strategy.exit(ctx(48), exits))
        self.assertTrue(strategy.exit(ctx(52), exits))
        self.assertFalse(strategy.exit(ctx(50), exits))

    def test_invalid_edges_leave_graph_intact(self):
        a, b = self.add("add"), self.add("multiply")
        self.graph.connect(Edge(a.id, "Result", b.id, "B"), self.rules)
        for invalid in (
            Edge(b.id, "Result", a.id, "A"),
            Edge(a.id, "Result", b.id, "B"),
            Edge(a.id, "bad", b.id, "A"),
        ):
            with self.assertRaises(ValueError):
                self.graph.connect(invalid, self.rules)
        self.assertEqual(len(self.graph.edges), 1)
        self.graph.remove(a.id)
        self.assertFalse(self.graph.edges)

    def test_spread_marks_and_exit(self):
        self.flow(self.add("floor"), self.add("profit"))
        strategy = Strategy(self.graph, self.rules)
        book = Portfolio()
        book.tick(100, {"A/USD": Quote(100, 99, 100)}, strategy, lambda _: None)
        self.assertEqual(book.cash, 9900)
        self.assertAlmostEqual(book.snapshot()["changes"][-1], -0.01)
        result = book.tick(105, {"A/USD": Quote(105, 104, 105)}, strategy, lambda _: None)
        self.assertEqual(result[0].prices, [(100, 100), (105, 105)])
        self.assertEqual(book.cash, 10004)
        self.assertEqual(book.fills, 2)

    def test_scaffold_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            target = create_rule(folder, "My check", "Buy", ["Threshold"], ["Level"], self.rules)
            self.assertTrue(Path(target).is_file())
            loaded, errors = load_rules(folder)
            self.assertEqual(errors, [])
            rule = loaded["my_check"]
            out = {}
            self.assertIs(rule.check(None, rule.inputs, rule.settings, out), False)
            self.assertEqual(out, {"Level": 0})
            with self.assertRaises(ValueError):
                create_rule(folder, "My check", "Buy", [], [], loaded)

    def test_account_restart_preserves_exit_graph_and_rejects_stale_writes(self):
        self.flow(self.add("floor"), self.add("profit"))
        original = Strategy(self.graph, self.rules)
        book = Portfolio()
        book.tick(10, {"BTC/USD": Quote(100, 100, 100)}, original, lambda _: None)
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "account.sqlite3"
            writer, stale = PaperLedger(db), PaperLedger(db)
            writer.load(self.rules)
            stale.load(self.rules)
            writer.save(book)
            with self.assertRaises(ValueError):
                stale.save(book)
            restored = PaperLedger(db).load(self.rules)
            restored.tick(20, {"BTC/USD": Quote(105, 105, 105)}, original, lambda _: None)
            self.assertEqual(restored.cash, 10005)
            self.assertEqual(restored.fills, 2)

    def test_calendar_periods(self):
        start, end = period_range("2024-01-31", "1", "Months")
        self.assertEqual(end - start, 29 * 86400)
        with self.assertRaises(ValueError):
            period_range("2024-13-31", "1", "Days")

    def test_chronological_replay_and_account_isolation(self):
        class FakeMarket:
            def __init__(self, cancel):
                self.cancel = cancel

            def symbols(self):
                return ["A/USD"]

            def history(self, symbol, start, end, interval):
                return [(7200, 105), (3600, 100)]

        self.flow(self.add("floor"), self.add("profit"))
        runner = Runner(FakeMarket)
        runner.start(Strategy(self.graph, self.rules), (0, 86400))
        runner.thread.join(3)
        self.assertFalse(runner.thread.is_alive())
        events = list(runner.events.queue)
        self.assertEqual(
            [v for k, v in events if k == "state"], ["Initializing...", "Stop", "Cleaning up...", "Start"]
        )
        book = [v for k, v in events if k == "validation_book"][-1]
        self.assertAlmostEqual(book["realized_r"], ((100 - 2.49) * 1.05 - 2.49) / 100 - 1)
        self.assertEqual((book["active"], book["closed"]), (0, 1))
        self.assertEqual([v[0] for k, v in events if k == "validation_end"], ["Completed"])
        self.assertEqual(runner.paper.cash, 10000)
        self.assertEqual(runner.paper.history, [])
