"""Exercise the actual Tk widgets without leaving a window or workspace file behind."""

import tempfile
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from revo.engine import Portfolio
from revo.graph import Strategy
from revo.market import Quote
from revo.ui.app import Studio
from revo.ui.dialogs import Validation
from revo.validation import PLANS, ValidationSettings


class DesktopTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.attributes("-alpha", 0.0)
        self.addCleanup(self.root.destroy)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Studio(self.root, folder.name)
        self.root.update()

    def test_editor_tabs_and_toolbox(self):
        app = self.app
        p = app.planner
        app.toggle_tab("Status")
        self.assertFalse(app.tabbar.winfo_ismapped())
        app.toggle_tab("Status")
        app.select_tab("Rule planner")
        self.root.update()
        self.assertTrue(app.tabbar.winfo_ismapped())
        p.change_category("Math")
        rule = app.registry["divide"]
        p.defaults["divide"][0]["B"] = 7
        p.tool_start(rule)
        p.tool_drop(SimpleNamespace(x_root=p.c.winfo_rootx() + 20, y_root=p.c.winfo_rooty() + 18))
        new = app.graph.nodes[p.selected]
        self.assertEqual(new.values["B"], 7)
        source = p.ports[(new.id, "out", "Result", False)]
        target = next(n for n in app.graph.nodes.values() if n.rule == "floor")
        end = p.ports[(target.id, "in", "Minimum", False)]
        p.press(SimpleNamespace(x=source[0], y=source[1]))
        p.release(SimpleNamespace(x=end[0], y=end[1]))
        self.assertTrue(any(e.source == new.id and e.target == target.id for e in app.graph.edges))
        p.selected = new.id
        p.delete_selected()
        self.assertEqual(len(app.graph.nodes), 4)
        for name in app.panels:
            app.toggle_panel(name)
            self.assertFalse(app.panels[name].get())
            app.toggle_panel(name)
        app.expand_console()
        self.assertTrue(app.expanded)
        self.root.after_cancel(app.save_job)
        app.save()
        self.assertTrue(app.save_path.exists())

    def test_variables_and_blue_series_connection(self):
        p = self.app.planner
        p.change_category("Variables")
        names = {r.name for r in p.registry.values() if r.kind == "Variables"}
        self.assertEqual(names, {"Price", "Price (Series)", "Transactions", "Transactions (Series)",
                                 "Volume", "Volume (Series)"})
        source = p.graph.add(p.registry["price_series"], 40, 350)
        source.settings["Interval min"] = 2
        target = p.graph.add(p.registry["fourier"], 340, 350)
        p.draw()
        start = p.ports[(source.id, "out", "Series", False)]
        end = p.ports[(target.id, "in", "Series", False)]
        p.press(SimpleNamespace(x=start[0], y=start[1]))
        p.motion(SimpleNamespace(x=end[0], y=end[1]))
        self.assertEqual(p.c.itemcget("preview", "fill"), "#64b5ff")
        p.release(SimpleNamespace(x=end[0], y=end[1]))
        edge = next(e for e in p.graph.edges if e.source == source.id)
        wire = next(item for item, action in p.actions.items() if action == ("edge", edge))
        self.assertEqual(p.c.itemcget(wire, "fill"), "#64b5ff")
        self.assertNotIn((source.id, "out", "", True), p.ports)

    def test_holdings_detail_and_custom_rule(self):
        app = self.app
        app.generate_rule("Sample", "Sell", [], [])
        self.assertIn("sample", app.registry)
        book = Portfolio()
        strategy = Strategy(app.graph, app.registry)
        for stamp, price in ((1, 9), (2, 10)):
            book.tick(stamp, {"A/USD": Quote(price, price, price)}, strategy, lambda _: None)
        app.update_book("Paper", book.snapshot())
        app.open_position("A/USD")
        self.assertEqual(app.active, "A/USD · Paper")
        self.assertEqual(app.views[app.active].chart.points, [(2, 10)])
        book.tick(3, {"A/USD": Quote(10.1, 10.1, 10.1)}, strategy, lambda _: None)
        app.update_book("Paper", book.snapshot())
        self.assertEqual(app.views[app.active].chart.points[-1], (3, 10.1))

    def test_validation_tab_progress_calculator_and_restart(self):
        app = self.app
        paper = app.books["Paper"]
        with patch.object(app.runner, "start") as start:
            app.begin((0, 86400), ValidationSettings(100, "Standard"))
        start.assert_called_once()
        view = app.validation
        self.assertEqual(app.active, "Validation")
        self.assertEqual(app.mode, "Paper")
        self.assertIs(app.books["Paper"], paper)
        self.assertFalse(view.calculator.winfo_manager())
        self.assertFalse(hasattr(view, "table"))
        view.update_progress(dict(fraction=0.25, message="Loading history"))
        self.assertEqual(view.progress["value"], 25)
        self.assertIn("Estimated remaining", view.timing["text"])
        result = dict(active=1, closed=2, realized_r=-0.19211, unrealized_r=0.218875,
                      history=[(1, 0), (2, -0.19211)], buy_fees=7.47, sell_fees=4.48,
                      closed_multipliers=[1.1, 0.8], active_multipliers=[1.25])
        app.select_tab("Rule planner")
        app.runner.emit("validation_book", result)
        app.runner.emit("validation_end", ("Completed", "Validation complete"))
        self.root.after_cancel(app.poll_job)
        app.poll()
        self.assertEqual(app.active, "Rule planner")
        self.assertEqual(view.values["active"]["text"], "1")
        self.assertEqual(view.values["closed"]["text"], "2")
        self.assertEqual(view.progress["value"], 100)
        self.assertEqual(view.calculator.winfo_manager(), "pack")
        self.assertIn("$2.68", view.calculation["text"])
        view.risk.set("0")
        self.assertIn("positive", view.calculation["text"])
        view.risk.set("200")
        self.assertIn("$14.39", view.calculation["text"])
        self.assertIn("$7.47", view.fee_totals["text"])
        self.assertIn("Standard", view.fee_label["text"])
        app.toggle_tab("Validation")
        with patch.object(app.runner, "start"):
            app.begin((86400, 172800), ValidationSettings(25, "Ultra"))
        self.assertEqual(app.active, "Validation")
        self.assertIs(app.validation, view)
        self.assertFalse(view.calculator.winfo_manager())
        self.assertEqual(view.values["closed"]["text"], "0")
        self.assertEqual(view.progress["value"], 0)
        self.assertEqual(view.risk.get(), "25")
        self.assertIn("Ultra", view.fee_label["text"])
        app.stop_validation()
        self.assertTrue(app.runner.cancel.is_set())
        self.assertEqual(str(view.stop_button["state"]), "disabled")
        view.finish("Cancelled", "Cancelled")
        self.assertFalse(view.calculator.winfo_manager())
        self.assertIn("Partial", view.timing["text"])

    def test_validation_dialog_accepts_r_and_plan_and_rejects_invalid_r(self):
        run = Mock()
        dialog = Validation(self.root, run)
        dialog.attributes("-alpha", 0.0)
        self.assertFalse(hasattr(dialog, "fee_entries"))
        self.assertEqual(tuple(dialog.plan["values"]), PLANS)
        self.assertEqual(str(dialog.plan["state"]), "readonly")
        dialog.plan.set("Metal")

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        submit = next(w for w in descendants(dialog) if isinstance(w, tk.Button)
                      and w["text"] == "Run validation")
        for invalid in ("nan", "inf", "-1", "0", "abc"):
            dialog.risk.delete(0, "end")
            dialog.risk.insert(0, invalid)
            submit.invoke()
            run.assert_not_called()
            self.assertIn("positive", dialog.error["text"])
        dialog.risk.delete(0, "end")
        dialog.risk.insert(0, "250")
        submit.invoke()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[1], ValidationSettings(250, "Metal"))
