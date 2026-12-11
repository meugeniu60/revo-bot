import tkinter as tk
from datetime import datetime, timezone
from tkinter import ttk

from . import theme as t


def date_text(stamp, fmt="%d %b %Y  %H:%M"):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime(fmt)


def money(value):
    if value == 0 or abs(value) >= 1:
        return f"${value:,.2f}"
    return f"${value:.5g}"


class Chart(tk.Canvas):
    def __init__(self, parent, format_value=money):
        super().__init__(parent, bg=t.CARD, highlightthickness=0, height=198)
        self.points = []
        self.empty = ""
        self.format_value = format_value
        self.bind("<Configure>", lambda _: self.draw())

    def set(self, points, empty):
        self.points, self.empty = points, empty
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 60 or h < 45:
            return
        left, right, top, bottom = 16, w - 90, 16, h - 33
        for i in range(4):
            y = top + (bottom - top) * i / 3
            self.create_line(left, y, right, y, fill=t.LINE, dash=(3, 5))
        if not self.points:
            self.create_text(w / 2, h / 2, text=self.empty, fill=t.MUTED, font=(t.FONT, 10))
            return
        first, last = self.points[0][0], self.points[-1][0]
        low = min(p[1] for p in self.points)
        high = max(p[1] for p in self.points)
        margin = (high - low) * 0.1 or max(abs(low) * 0.005, 0.000001)
        low, high = low - margin, high + margin
        for i in range(4):
            self.create_text(
                right + 8,
                top + (bottom - top) * i / 3,
                anchor="w",
                text=self.format_value(high - (high - low) * i / 3),
                fill=t.MUTED,
                font=(t.MONO, 9),
            )
        coords = []
        for stamp, value in self.points:
            x = left + (right - left) * (stamp - first) / max(0.001, last - first)
            y = bottom - (bottom - top) * (value - low) / (high - low)
            coords.extend((x, y))
        if len(coords) >= 4:
            self.create_polygon(left, bottom, *coords, coords[-2], bottom, fill="#283b35", outline="")
            self.create_line(*coords, fill=t.GREEN, width=2)
        x, y = coords[-2:]
        self.create_oval(x - 3, y - 3, x + 3, y + 3, fill=t.GREEN, outline="")
        fmt = "%d %b  %H:%M" if last - first < 86400 else "%d %b %Y"
        self.create_text(left, h - 13, anchor="w", text=date_text(first, fmt), fill=t.DIM, font=(t.MONO, 9))
        if last != first:
            self.create_text(
                right, h - 13, anchor="e", text=date_text(last, fmt), fill=t.DIM, font=(t.MONO, 9)
            )


class Status(t.ScrollArea):
    def __init__(self, parent, open_position, select_mode):
        super().__init__(parent, t.BG)
        self.open_position = open_position
        main = t.frame(self.body, t.BG)
        main.pack(fill="both", expand=True, padx=22, pady=16)
        head = t.frame(main, t.BG)
        head.pack(fill="x", pady=(0, 12))
        t.label(head, "Portfolio status", 19, bold=True).pack(side="left")
        self.mode = ttk.Combobox(head, state="readonly", values=["Paper"], width=14)
        self.mode.set("Paper")
        self.mode.pack(side="right")
        self.mode.bind("<<ComboboxSelected>>", lambda _: select_mode(self.mode.get()))
        self.metrics = []
        strip = t.frame(main, t.BG)
        strip.pack(fill="x")
        for i, name in enumerate(("Today", "This week", "This month", "All time")):
            strip.grid_columnconfigure(i, weight=1, uniform="metric")
            tile = t.frame(strip, t.CARD)
            tile.grid(row=0, column=i, sticky="ew", padx=(0, 6 if i < 3 else 0))
            t.label(tile, name, 10, t.MUTED).pack(anchor="w", padx=14, pady=(10, 0))
            v = t.label(tile, "0.00%", 21, mono=True)
            v.pack(anchor="w", padx=14, pady=(2, 10))
            self.metrics.append(v)
        panel = t.frame(main, t.CARD)
        panel.pack(fill="x", pady=12)
        h = t.frame(panel, t.CARD)
        h.pack(fill="x", padx=14, pady=(10, 0))
        t.label(h, "Available funds", 13, bold=True).pack(side="left")
        self.cash = t.label(h, mono=True, color=t.GREEN, size=14)
        self.cash.pack(side="right")
        self.chart = Chart(panel)
        self.chart.pack(fill="x")
        head = t.frame(main, t.BG)
        head.pack(fill="x", pady=(0, 6))
        t.label(head, "Active positions", 14, bold=True).pack(side="left")
        self.fills = t.label(head, color=t.MUTED, size=9)
        self.fills.pack(side="right")
        columns = ("market", "entry", "bid", "return")
        self.table = ttk.Treeview(
            main,
            columns=columns,
            show="headings",
            style="Positions.Treeview",
            height=1,
            selectmode="browse",
            cursor="hand2",
        )
        self.table.pack(fill="x")
        for key, title in zip(columns, ("Market", "Entry price", "Current bid", "Return")):
            self.table.heading(key, text=title, anchor="w")
            self.table.column(key, anchor="w", width=100, minwidth=60)
        self.table.bind("<ButtonRelease-1>", self.open_row)
        self.table.bind(
            "<Return>", lambda _: self.open_position(self.table.focus()) if self.table.focus() else None
        )
        self.empty = t.label(main, "No open positions", 10, t.MUTED, bg=t.CARD)

    def open_row(self, event):
        symbol = self.table.identify_row(event.y)
        if symbol:
            self.open_position(symbol)

    def update_book(self, name, data, modes):
        self.mode.configure(values=tuple(modes))
        self.mode.set(name)
        for w, value in zip(self.metrics, data["changes"]):
            w.configure(text=f"{value:+.2f}%", fg=t.GREEN if value > 0 else t.RED if value < 0 else t.TEXT)
        self.cash.configure(text=money(data["cash"]))
        self.chart.set(
            [(stamp, cash) for stamp, cash, _ in data["history"]], "Waiting for the first portfolio update"
        )
        self.fills.configure(text=f"{len(data['positions'])} open   /   {data['fills']} fills")
        for symbol in self.table.get_children():
            if symbol not in data["positions"]:
                self.table.delete(symbol)
        for index, (symbol, p) in enumerate(sorted(data["positions"].items())):
            change = (p["last"] / p["entry"] - 1) * 100
            values = (symbol, money(p["entry"]), money(p["last"]), f"{change:+.2f}%")
            if self.table.exists(symbol):
                self.table.item(symbol, values=values)
            else:
                self.table.insert("", index, iid=symbol, values=values)
        self.table.configure(height=len(data["positions"]))
        if data["positions"]:
            self.empty.pack_forget()
        else:
            self.empty.pack(fill="x", ipady=8)


class PositionView(tk.Frame):
    def __init__(self, parent, mode, p):
        super().__init__(parent, bg=t.BG)
        header = t.frame(self, t.BG)
        header.pack(fill="x", padx=22, pady=(18, 2))
        t.label(header, p["symbol"], 22, bold=True).pack(side="left")
        self.tag = t.label(header, mode, 10, t.ORANGE)
        self.tag.pack(side="right")
        t.label(
            self,
            f"Entry {money(p['entry'])}   ·   {p['units']:.8g} units   ·   Opened {date_text(p['opened'])} UTC",
            10,
            t.MUTED,
        ).pack(anchor="w", padx=22, pady=(0, 16))
        self.chart = Chart(self)
        self.chart.pack(fill="both", expand=True, padx=22, pady=(0, 20))
        self.update_position(p)

    def update_position(self, p):
        self.chart.set(p["prices"], "Waiting for a price")
