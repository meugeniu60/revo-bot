import calendar
import tkinter as tk
from datetime import date, datetime, timedelta, timezone
from tkinter import ttk

from . import theme as t


class Dialog(tk.Toplevel):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.title(title)
        self.configure(bg=t.PANEL)
        self.transient(parent)
        self.geometry(f"+{parent.winfo_rootx() + 100}+{parent.winfo_rooty() + 80}")
        self.body = t.frame(self)
        self.body.pack(fill="both", expand=True, padx=20, pady=16)
        t.label(self.body, title, 17, bold=True).pack(anchor="w", pady=(0, 12))
        self.grab_set()
        self.bind("<Escape>", lambda _: self.destroy())

    def line(self, title):
        line = t.frame(self.body)
        line.pack(fill="x", pady=4)
        t.label(line, title, 10, t.MUTED, width=14, anchor="w").pack(side="left")
        return line

    def finish(self, text, callback):
        self.error = t.label(self.body, color=t.RED, wraplength=390, justify="left")
        self.error.pack(fill="x", pady=4)
        row = t.frame(self.body)
        row.pack(fill="x")

        def submit():
            try:
                callback()
            except (ValueError, OSError) as exc:
                self.error.configure(text=str(exc))
                return
            self.destroy()

        t.button(row, text, submit, bg=t.ORANGE, color=t.BG, padx=14, pady=4).pack(side="right")
        t.button(row, "Cancel", self.destroy, padx=12).pack(side="right", padx=6)


class NewRule(Dialog):
    def __init__(self, parent, create):
        super().__init__(parent, "New rule")
        name = t.entry(self.line("Rule name"), width=27)
        name.pack(side="left", ipady=4)
        name.focus_set()
        kind = ttk.Combobox(self.line("Type"), state="readonly", values=("Buy", "Sell"), width=12)
        kind.set("Buy")
        kind.pack(side="left")
        portrows = []
        for title in ("Inputs", "Outputs"):
            count = tk.StringVar(self, value="0")
            row = self.line(title)
            spin = tk.Spinbox(
                row,
                from_=0,
                to=64,
                width=4,
                textvariable=count,
                bg=t.FIELD,
                fg=t.TEXT,
                buttonbackground=t.CARD,
                relief="flat",
                insertbackground=t.TEXT,
            )
            spin.pack(side="left")
            names = t.entry(row, width=27)
            names.pack(side="left", padx=(6, 0), ipady=3)
            portrows.append((count, spin, names))
        t.label(self.body, "Enter port names in order, separated by commas.", 9, t.MUTED).pack(
            anchor="w", pady=6
        )

        def change(*_):
            for count, spin, names in portrows:
                enabled = kind.get() == "Buy"
                if not enabled:
                    count.set("0")
                    names.delete(0, "end")
                for w in (spin, names):
                    w.configure(state="normal" if enabled else "disabled")

        kind.bind("<<ComboboxSelected>>", change)

        def submit():
            ports = []
            for count, _, names in portrows:
                parts = [s.strip() for s in names.get().split(",")] if names.get().strip() else []
                if int(count.get()) != len(parts):
                    raise ValueError("The number of names must match the port count.")
                ports.append(parts)
            create(name.get(), kind.get(), *ports)

        self.finish("Create", submit)


def period_range(text, number, unit):
    try:
        start = date.fromisoformat(text)
        n = int(number)
        if n < 1:
            raise ValueError
        if unit in ("Months", "Years"):
            count = start.year * 12 + start.month - 1 + n * (12 if unit == "Years" else 1)
            year, month = divmod(count, 12)
            end = date(year, month + 1, min(start.day, calendar.monthrange(year, month + 1)[1]))
        else:
            end = start + timedelta(days=n * (7 if unit == "Weeks" else 1))
    except (ValueError, OverflowError):
        raise ValueError("Enter a valid YYYY-MM-DD date and a positive whole number.") from None
    midnight = datetime.min.time()
    a, b = (datetime.combine(d, midnight, timezone.utc).timestamp() for d in (start, end))
    if b > datetime.now(timezone.utc).timestamp():
        raise ValueError("Choose a period ending in the past.")
    return a, b


class Validation(Dialog):
    def __init__(self, parent, run):
        super().__init__(parent, "Validation run")
        start = t.entry(self.line("Start date (UTC)"), width=16)
        start.insert(0, (datetime.now(timezone.utc).date() - timedelta(days=7)).isoformat())
        start.pack(side="left", ipady=4)
        count = t.entry(self.line("Duration"), width=8)
        count.insert(0, "1")
        count.pack(side="left", ipady=4)
        unit = tk.StringVar(self, value="Weeks")
        choices = t.frame(self.body)
        choices.pack(fill="x", pady=10)
        for name in ("Days", "Weeks", "Months", "Years"):
            tk.Radiobutton(
                choices,
                text=name,
                value=name,
                variable=unit,
                bg=t.PANEL,
                fg=t.TEXT,
                activebackground=t.PANEL,
                activeforeground=t.TEXT,
                selectcolor=t.FIELD,
            ).pack(side="left")
        self.finish("Run validation", lambda: run(period_range(start.get(), count.get(), unit.get())))
