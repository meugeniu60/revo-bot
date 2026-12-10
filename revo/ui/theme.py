import tkinter as tk
from tkinter import ttk

BG = "#101317"
PANEL = "#171b20"
CARD = "#1e232a"
FIELD = "#13171c"
LINE = "#323942"
TEXT = "#eef0ef"
MUTED = "#a8afb7"
DIM = "#818b97"
ORANGE = "#ffae6a"
GREEN = "#82d9af"
RED = "#ff606b"
PURPLE = "#b8a2eb"
BLUE = "#64b5ff"
COLORS = {"Buy": GREEN, "Sell": "#f3918b", "Math": PURPLE, "Variables": ORANGE}
FONT = "Segoe UI"
MONO = "Consolas"


def frame(parent, bg=PANEL, **kw):
    return tk.Frame(parent, bg=bg, **kw)


def label(parent, text="", size=10, color=TEXT, bg=None, bold=False, mono=False, **kw):
    return tk.Label(
        parent,
        text=text,
        fg=color,
        bg=bg or parent["bg"],
        font=(MONO if mono else FONT, size, "bold" if bold else "normal"),
        **kw,
    )


def button(parent, text, command, bg=None, color=TEXT, **kw):
    return tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg or parent["bg"],
        fg=color,
        activebackground=LINE,
        activeforeground=TEXT,
        relief="flat",
        bd=0,
        highlightthickness=0,
        cursor="hand2",
        font=(FONT, 10),
        **kw,
    )


def entry(parent, **kw):
    return tk.Entry(
        parent,
        bg=FIELD,
        fg=TEXT,
        insertbackground=TEXT,
        relief="flat",
        highlightthickness=1,
        highlightbackground=LINE,
        highlightcolor=ORANGE,
        font=(MONO, 10),
        **kw,
    )


def style(root):
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", font=(FONT, 10), background=PANEL, foreground=TEXT)
    s.configure(
        "TCombobox",
        fieldbackground=FIELD,
        background=CARD,
        foreground=TEXT,
        arrowcolor=MUTED,
        bordercolor=LINE,
        padding=3,
    )
    s.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)])
    s.configure(
        "Vertical.TScrollbar",
        troughcolor=PANEL,
        background=LINE,
        arrowcolor=DIM,
        bordercolor=PANEL,
        lightcolor=PANEL,
        darkcolor=PANEL,
        arrowsize=11,
    )
    s.configure(
        "Positions.Treeview",
        background=CARD,
        fieldbackground=CARD,
        foreground=TEXT,
        borderwidth=0,
        rowheight=31,
        font=(MONO, 10),
    )
    s.configure(
        "Positions.Treeview.Heading",
        background=PANEL,
        foreground=MUTED,
        relief="flat",
        font=(FONT, 9),
        padding=6,
    )
    s.map("Positions.Treeview", background=[("selected", LINE)])
    root.option_add("*TCombobox*Listbox.background", CARD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*Menu.background", PANEL)
    root.option_add("*Menu.foreground", TEXT)
    root.option_add("*Menu.activeBackground", LINE)
    root.option_add("*Menu.activeForeground", TEXT)


class ScrollArea(tk.Frame):
    def __init__(self, parent, bg=PANEL):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")

        def scroll_changed(first, last):
            bar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                bar.grid_remove()
            else:
                bar.grid()

        self.canvas.configure(yscrollcommand=scroll_changed)
        self.body = frame(self.canvas, bg)
        self.window = self.canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.window, width=e.width))

    @staticmethod
    def wheel(event):
        w = event.widget.winfo_containing(event.x_root, event.y_root)
        while w is not None:
            if isinstance(w, ScrollArea):
                w.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
                return "break"
            w = getattr(w, "master", None)
