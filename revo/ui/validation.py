"""Dedicated validation results, progress, and stake calculator."""

import time
import tkinter as tk
import webbrowser
from tkinter import ttk

from ..validation import FEE_SOURCE, calculate_profit
from . import theme as t
from .portfolio import Chart, date_text, money


def duration_text(seconds):
    seconds = max(0, int(seconds))
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{hours}h {minutes:02}m" if hours else f"{minutes}m {seconds:02}s"


class ValidationView(t.ScrollArea):
    def __init__(self, parent, stop):
        super().__init__(parent, t.BG)
        self.running = False
        self.result = None
        self.settings = None
        self.fraction = 0.0
        self.started = 0.0
        self.last_clock = 0.0
        main = t.frame(self.body, t.BG)
        main.pack(fill="both", expand=True, padx=22, pady=16)
        head = t.frame(main, t.BG)
        head.pack(fill="x")
        t.label(head, "Validation", 19, bold=True).pack(side="left")
        self.stop_button = t.button(head, "Stop validation", stop, color=t.RED)
        self.stop_button.pack(side="right")
        self.period_label = t.label(main, color=t.MUTED)
        self.period_label.pack(anchor="w", pady=(4, 8))
        self.phase = t.label(main, "Ready", color=t.ORANGE, wraplength=700, justify="left")
        self.phase.pack(anchor="w")
        self.progress = ttk.Progressbar(main, maximum=100, mode="determinate")
        self.progress.pack(fill="x", pady=6)
        self.timing = t.label(main, color=t.MUTED)
        self.timing.pack(anchor="w", pady=(0, 12))
        strip = t.frame(main, t.BG)
        strip.pack(fill="x")
        self.values = {}
        for i, (key, title) in enumerate((("active", "Active positions"), ("closed", "Closed positions"),
                                        ("realized_r", "Realized P/L"), ("unrealized_r", "Unrealized P/L"))):
            strip.grid_columnconfigure(i, weight=1, uniform="validation")
            tile = t.frame(strip, t.CARD)
            tile.grid(row=0, column=i, sticky="ew", padx=(0, 6 if i < 3 else 0))
            t.label(tile, title, 10, t.MUTED).pack(anchor="w", padx=12, pady=(10, 0))
            self.values[key] = t.label(tile, "0", 18, mono=True)
            self.values[key].pack(anchor="w", padx=12, pady=(2, 10))
        self.fee_label = t.label(main, color=t.MUTED, justify="left", wraplength=700)
        self.fee_label.pack(anchor="w", pady=10)
        self.fee_totals = t.label(main, color=t.MUTED)
        self.fee_totals.pack(anchor="w", pady=(0, 10))
        panel = t.frame(main, t.CARD)
        panel.pack(fill="x", pady=(0, 12))
        t.label(panel, "Realized profit / loss in R", 13, bold=True).pack(anchor="w", padx=14, pady=(10, 0))
        self.chart = Chart(panel, lambda v: f"{v:+.3f} R")
        self.chart.pack(fill="x")
        self.calculator = t.frame(main, t.CARD)
        t.label(self.calculator, "Profit / loss calculator", 14, bold=True).pack(anchor="w", padx=14, pady=10)
        row = t.frame(self.calculator, t.CARD)
        row.pack(fill="x", padx=14)
        t.label(row, "Amount per buy (1R), USD", color=t.MUTED).pack(side="left")
        self.risk = tk.StringVar(self, value="100")
        self.risk_entry = t.entry(row, textvariable=self.risk, width=14)
        self.risk_entry.pack(side="left", padx=12, ipady=4)
        self.risk.trace_add("write", lambda *_: self.calculate())
        t.label(self.calculator, "Changing R recalculates both fees for every position using the selected plan.\n"
                "The chart and counters above retain the original run settings.",
                9, t.MUTED, justify="left").pack(anchor="w", padx=14, pady=(8, 0))
        self.calculation = t.label(self.calculator, justify="left", mono=True, wraplength=700)
        self.calculation.pack(anchor="w", padx=14, pady=10)
        t.label(main, "Open positions are marked at their last available replay price; no sale is assumed.\n"
                "Candle replay provides price and volume; transaction-count inputs are unavailable.\n"
                "USD ordinary-crypto fees only. Excludes monthly fair usage, spreads and stablecoin-specific pricing.",
                9, t.MUTED, justify="left", wraplength=700).pack(anchor="w", pady=6)
        t.button(main, "Revolut fee schedule", lambda: webbrowser.open(FEE_SOURCE), color=t.BLUE).pack(anchor="w")

    def begin(self, period, settings):
        self.settings = settings
        self.running = True
        self.risk.set(f"{settings.risk:g}")
        self.started = time.monotonic()
        self.fraction = 0.0
        self.last_clock = 0.0
        self.calculator.pack_forget()
        self.calculation.configure(text="")
        self.stop_button.configure(state="normal")
        self.phase.configure(text="Connecting to market", fg=t.ORANGE)
        self.period_label.configure(text=f"{date_text(period[0])} — {date_text(period[1])} UTC")
        self.fee_label.configure(text=f"Run: {settings.plan} · 1R = {money(settings.risk)} USD · "
                                 f"Fee per buy: {money(settings.buy_fee)}\n"
                                 "Each sale uses its own transaction value to determine the fee.")
        self.update_book(dict(active=0, closed=0, realized_r=0.0, unrealized_r=0.0, history=[],
                              buy_fees=0.0, sell_fees=0.0))
        self.progress.configure(value=0)
        self.refresh_clock()

    def update_book(self, result):
        self.result = result
        for key, label in self.values.items():
            value = result[key]
            text = f"{value:+.4f} R" if key.endswith("_r") else str(value)
            color = t.GREEN if key.endswith("_r") and value > 0 else t.RED if value < 0 else t.TEXT
            label.configure(text=text, fg=color)
        self.chart.set(result["history"], "Waiting for replay results")
        self.fee_totals.configure(text=f"Buy fees paid: {money(result['buy_fees'])}  ·  "
                                  f"Sell fees paid: {money(result['sell_fees'])}")

    def update_progress(self, progress):
        if not self.running:
            return
        self.fraction = progress["fraction"]
        self.progress.configure(value=100 * self.fraction)
        self.phase.configure(text=progress["message"])
        self.refresh_clock(force=True)

    def refresh_clock(self, force=False):
        if not self.running:
            return
        now = time.monotonic()
        if not force and now - self.last_clock < 1:
            return
        self.last_clock = now
        elapsed = now - self.started
        eta = duration_text(elapsed * (1 - self.fraction) / self.fraction) if self.fraction else "Estimating…"
        self.timing.configure(text=f"{self.fraction:.1%}  ·  Elapsed {duration_text(elapsed)}  ·  "
                              f"Estimated remaining: {eta}")

    def finish(self, state, message):
        self.running = False
        self.stop_button.configure(state="disabled")
        self.phase.configure(text=f"{state}: {message}", fg=t.GREEN if state == "Completed" else t.RED)
        elapsed = duration_text(time.monotonic() - self.started)
        self.timing.configure(text=f"Elapsed {elapsed}" + (" · 100%" if state == "Completed" else " · Partial results"))
        if state == "Completed":
            self.fraction = 1.0
            self.progress.configure(value=100)
            self.calculator.pack(fill="x", pady=8)
            self.calculate()
        else:
            self.calculator.pack_forget()

    def calculate(self):
        if self.running or self.result is None or self.settings is None:
            return
        try:
            risk = float(self.risk.get())
        except ValueError:
            self.calculation.configure(text="Enter a positive USD amount for R.", fg=t.RED)
            return
        try:
            values = calculate_profit(self.result, self.settings, risk)
        except ValueError as exc:
            self.calculation.configure(text=str(exc), fg=t.RED)
            return
        self.calculation.configure(text=(
            f"Realized P/L (closed positions): {money(values['realized'])}\n"
            f"Unrealized P/L (open positions): {money(values['unrealized'])}\n"
            f"Combined P/L: {money(values['total'])}\n"
            f"Buy fees: {money(values['buy_fees'])}   Sell fees: {money(values['sell_fees'])}\n"
            "All fees above are already deducted from P/L."
        ), fg=t.TEXT)
