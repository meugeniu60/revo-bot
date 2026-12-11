import json
import tkinter as tk
from collections import deque
from datetime import datetime
from pathlib import Path
from queue import Empty
from tkinter import messagebox, ttk

from ..engine import Portfolio, Runner
from ..graph import Graph, Strategy
from ..ledger import PaperLedger
from ..rules import create_rule, load_rules
from ..validation import ValidationSettings
from . import theme as t
from .dialogs import NewRule, Validation
from .planner import Planner
from .portfolio import PositionView, Status
from .validation import ValidationView


class Console(tk.Frame):
    def __init__(self, parent, expand, close):
        super().__init__(parent, bg=t.PANEL)
        self.messages = deque(maxlen=1500)
        header = t.frame(self)
        header.pack(fill="x", padx=12, pady=(5, 2))
        t.label(header, "›_", 11, t.ORANGE, mono=True, bold=True).pack(side="left")
        t.label(header, "Console", 10, bold=True).pack(side="left", padx=(6, 15))
        self.filters = []
        for values, width in (
            (("All types", "Info", "Trade", "Warning", "Error"), 10),
            (("All sources", "Workspace", "Engine", "Market", "Paper", "Validation", "Planner"), 13),
        ):
            select = ttk.Combobox(header, state="readonly", values=values, width=width, font=(t.FONT, 9))
            select.current(0)
            select.pack(side="left", padx=3)
            select.bind("<<ComboboxSelected>>", lambda _: self.render())
            self.filters.append(select)
        t.button(header, "×", close, width=3).pack(side="right")
        self.expand_btn = t.button(header, "Expand", expand, color=t.MUTED)
        self.expand_btn.pack(side="right")
        self.out = tk.Text(
            self,
            bg=t.PANEL,
            fg=t.TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=(t.MONO, 9),
            wrap="none",
            state="disabled",
            height=3,
        )
        self.out.pack(fill="both", expand=True, padx=12, pady=(0, 5))
        for name, color in (
            ("Info", t.MUTED),
            ("Warning", t.ORANGE),
            ("Error", t.RED),
            ("Trade", t.GREEN),
            ("time", t.DIM),
        ):
            self.out.tag_configure(name, foreground=color)

    def add(self, level, source, message):
        line = (datetime.now().strftime("%H:%M:%S"), level, source, message)
        self.messages.append(line)
        self.out.configure(state="normal")
        self.insert(line)
        if int(self.out.index("end-1c").split(".")[0]) > 1501:
            self.out.delete("1.0", "2.0")
        self.out.configure(state="disabled")
        self.out.see("end")

    def insert(self, line):
        stamp, level, source, message = line
        if self.filters[0].get() in ("All types", level) and self.filters[1].get() in ("All sources", source):
            self.out.insert("end", stamp + "  ", "time")
            self.out.insert("end", f"{level.upper():7} {source:11} ", level)
            self.out.insert("end", message + "\n")

    def render(self):
        self.out.configure(state="normal")
        self.out.delete("1.0", "end")
        for line in self.messages:
            self.insert(line)
        self.out.configure(state="disabled")
        self.out.see("end")


class Studio:
    def __init__(self, root, project=None, runner=None):
        self.root = root
        self.project = Path(project or Path(__file__).resolve().parents[2])
        self.save_path = self.project / ".revo-workspace.json"
        self.rules_path = self.project / "custom_rules"
        self.save_job = None
        self.save_enabled = True
        self.registry, errors = load_rules(self.rules_path)
        self.graph = Graph.starter(self.registry)
        if self.save_path.exists():
            try:
                self.graph = Graph.load(json.loads(self.save_path.read_text(encoding="utf-8")), self.registry)
            except Exception as exc:
                self.save_enabled = False
                errors.append(
                    f"Could not load {self.save_path.name}: {exc}. Autosave paused to preserve the saved graph."
                )
        self.runner = runner or Runner(ledger=PaperLedger(self.project / ".revo-paper.sqlite3"))
        self.state = "Start"
        self.started_paper = False
        self.closing = False
        self.books = {"Paper": Portfolio().snapshot()}
        self.mode = "Paper"
        self.views = {}
        self.visible = []
        self.active = None
        self.expanded = False
        root.title("Revo Studio")
        root.configure(bg=t.BG)
        root.geometry(
            f"{min(1400, int(root.winfo_screenwidth() * 0.90))}x{min(900, int(root.winfo_screenheight() * 0.84))}"
        )
        root.minsize(820, 570)
        t.style(root)
        root.bind_all("<MouseWheel>", t.ScrollArea.wheel, add="+")
        self.toolbar()
        self.tabbar = t.frame(root, t.BG)
        self.tabbar.pack(fill="x")
        self.dock = t.frame(root, t.LINE, height=110)
        self.dock.pack(side="bottom", fill="x")
        self.dock.pack_propagate(False)
        self.control = t.frame(self.dock, t.PANEL, width=178)
        self.control.pack_propagate(False)
        self.start_button = t.button(self.control, "Start", self.action, bg=t.GREEN, color=t.BG, padx=10)
        self.start_button.configure(font=(t.FONT, 16, "bold"))
        self.start_button.pack(fill="both", expand=True, padx=12, pady=12)
        self.console = Console(self.dock, self.expand_console, lambda: self.toggle_panel("Console"))
        self.host = t.frame(root, t.BG)
        self.host.pack(fill="both", expand=True)
        self.empty = t.label(self.host, "Open a tab from View", 12, t.MUTED)
        self.planner = Planner(self.host, self.graph, self.registry, self.changed, self.report, self.new_rule)
        self.status = Status(self.host, self.open_position, self.select_mode)
        self.validation = None
        self.views = {"Rule planner": self.planner, "Status": self.status}
        self.visible = list(self.views)
        self.panels = {k: tk.BooleanVar(root, value=True) for k in ("Bot control", "Console", "Toolbox")}
        self.layout_panels()
        self.select_tab("Rule planner")
        self.select_mode("Paper")
        self.log("Info", "Workspace", "Workspace ready. Paper trading uses the Revolut X public feed.")
        for error in errors:
            self.log("Error", "Workspace", error)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.poll_job = root.after(60, self.poll)
        root.bind("<Destroy>", self.on_destroy, add="+")
        self.runner.restore_preview(self.registry.copy())

    def on_destroy(self, event):
        if event.widget is self.root:
            for job in (self.poll_job, self.save_job):
                if job:
                    self.root.after_cancel(job)

    def toolbar(self):
        bar = t.frame(self.root, t.PANEL)
        bar.pack(fill="x")
        logo = tk.Canvas(bar, width=32, height=32, bg=t.PANEL, highlightthickness=0)
        logo.pack(side="left", padx=(15, 5), pady=8)
        logo.create_polygon(2, 25, 11, 7, 18, 7, 9, 25, fill=t.ORANGE, outline="")
        logo.create_polygon(13, 25, 22, 7, 29, 7, 20, 25, fill=t.ORANGE, outline="")
        t.label(bar, "Revo", 16, bold=True).pack(side="left")
        t.label(bar, "Studio", 16, color=t.MUTED).pack(side="left", padx=(3, 20))
        self.menus = {}
        for title in ("File", "View"):
            b = tk.Menubutton(
                bar,
                text=title,
                bg=t.PANEL,
                fg=t.TEXT,
                bd=0,
                activebackground=t.LINE,
                activeforeground=t.TEXT,
                font=(t.FONT, 10),
                padx=10,
                pady=5,
            )
            m = tk.Menu(b, tearoff=False)
            b.configure(menu=m)
            b.pack(side="left")
            self.menus[title] = m
        file = self.menus["File"]
        file.add_command(label="New Rule…", command=self.new_rule)
        file.add_command(label="Reload Rules", command=self.reload_rules)
        file.add_separator()
        file.add_command(label="Validation Run…", command=self.validation_dialog)
        file.add_separator()
        file.add_command(label="Exit", command=self.close)
        self.menus["View"].configure(postcommand=self.view_menu)
        self.indicator = t.label(bar, "●  Idle", 9, t.MUTED)
        self.indicator.pack(side="right", padx=(0, 16))
        t.label(bar, "Paper trading", 10, t.ORANGE).pack(side="right", padx=14)
        t.frame(self.root, t.LINE, height=1).pack(fill="x")

    def view_menu(self):
        menu = self.menus["View"]
        menu.delete(0, "end")
        self.menu_vars = []
        for key in self.views:
            var = tk.BooleanVar(self.root, value=key in self.visible)
            self.menu_vars.append(var)
            menu.add_checkbutton(label=key, variable=var, command=lambda k=key: self.toggle_tab(k))
        menu.add_separator()
        for key, var in self.panels.items():
            menu.add_checkbutton(label=key, variable=var, command=self.layout_panels)

    def select_tab(self, key):
        for widget in self.host.winfo_children():
            widget.pack_forget()
        self.active = key
        if key is not None:
            if key not in self.visible:
                self.visible.append(key)
            self.views[key].pack(fill="both", expand=True)
        else:
            self.empty.pack(expand=True)
        for child in self.tabbar.winfo_children():
            child.destroy()
        if len(self.visible) <= 1:
            self.tabbar.pack_forget()
            return
        self.tabbar.pack(before=self.host, fill="x")
        for name in self.visible:
            active = key == name
            bg = t.CARD if active else t.BG
            tab = t.frame(self.tabbar, bg)
            tab.pack(side="left", padx=(1, 0))
            t.button(
                tab,
                name,
                lambda k=name: self.select_tab(k),
                bg=bg,
                color=t.TEXT if active else t.MUTED,
                padx=12,
                pady=4,
            ).grid(row=0, column=0)
            t.button(tab, "×", lambda k=name: self.toggle_tab(k), bg=bg, color=t.DIM, width=2).grid(
                row=0, column=1
            )
            t.frame(tab, t.ORANGE if active else t.LINE, height=2).grid(
                row=1, column=0, columnspan=2, sticky="ew"
            )

    def toggle_tab(self, key):
        if key in self.visible:
            i = self.visible.index(key)
            self.visible.remove(key)
            target = (
                self.active
                if self.active != key
                else self.visible[min(i, len(self.visible) - 1)]
                if self.visible
                else None
            )
            self.select_tab(target)
        else:
            self.select_tab(key)

    def toggle_panel(self, key):
        self.panels[key].set(not self.panels[key].get())
        self.layout_panels()

    def layout_panels(self):
        self.control.pack_forget()
        self.console.pack_forget()
        if self.panels["Bot control"].get():
            self.control.pack(side="left", fill="y", pady=(1, 0))
        if self.panels["Console"].get():
            self.console.pack(side="left", fill="both", expand=True, padx=(1, 0), pady=(1, 0))
        visible = self.panels["Console"].get() or self.panels["Bot control"].get()
        if visible:
            self.dock.pack(side="bottom", fill="x", before=self.host)
            self.dock.configure(height=245 if self.expanded and self.panels["Console"].get() else 110)
        else:
            self.dock.pack_forget()
        if self.panels["Toolbox"].get():
            self.planner.toolbox.grid()
        else:
            self.planner.toolbox.grid_remove()

    def expand_console(self):
        self.expanded = not self.expanded
        self.console.expand_btn.configure(text="Collapse" if self.expanded else "Expand")
        self.layout_panels()

    def log(self, level, source, message):
        self.console.add(level, source, message)

    def report(self, message):
        self.log("Warning", "Planner", message)
        self.planner.hint.configure(text=message)

    def changed(self):
        if self.save_job:
            self.root.after_cancel(self.save_job)
        self.save_job = self.root.after(500, self.save)

    def save(self):
        self.save_job = None
        if self.save_enabled:
            try:
                temporary = self.save_path.with_suffix(".tmp")
                temporary.write_text(json.dumps(self.graph.dump(), indent=2), encoding="utf-8")
                temporary.replace(self.save_path)
            except OSError as exc:
                self.log("Error", "Workspace", f"Could not save planner: {exc}")

    def new_rule(self):
        NewRule(self.root, self.generate_rule)

    def generate_rule(self, name, kind, inputs, outputs):
        path = create_rule(self.rules_path, name, kind, inputs, outputs, self.registry)
        self.reload_rules()
        self.planner.change_category(kind)
        self.log("Info", "Planner", f"Created {path}. Edit check(), then use File → Reload Rules.")

    def reload_rules(self):
        registry, errors = load_rules(self.rules_path)
        for error in errors:
            self.log("Error", "Planner", error)
        try:
            graph = Graph.load(self.graph.dump(), registry)
        except (ValueError, KeyError) as exc:
            self.report(f"Rule reload could not preserve the current graph: {exc}")
            return
        self.graph = self.planner.graph = graph
        self.registry = self.planner.registry = registry
        self.planner.defaults.clear()
        self.planner.build_tools()
        self.planner.draw()
        self.log("Info", "Planner", f"Loaded {len(registry)} block definitions.")

    def select_mode(self, name):
        self.mode = name
        self.status.update_book(name, self.books[name], self.books)

    def open_position(self, symbol):
        p = self.books[self.mode]["positions"][symbol]
        key = f"{symbol} · {self.mode}"
        if key in self.views and self.views[key].opened != p["opened"]:
            self.views[key].destroy()
            del self.views[key]
        if key not in self.views:
            view = PositionView(self.host, self.mode, p)
            view.opened, view.mode, view.symbol = p["opened"], self.mode, symbol
            self.views[key] = view
        self.select_tab(key)

    def update_book(self, name, book):
        self.books[name] = book
        self.select_mode(self.mode)
        for view in self.views.values():
            if isinstance(view, PositionView) and view.mode == name:
                position = book["positions"].get(view.symbol)
                if position and position["opened"] == view.opened:
                    view.update_position(position)
                else:
                    view.tag.configure(text=f"{name} · Closed")

    def validation_dialog(self):
        if self.state != "Start":
            messagebox.showinfo(
                "Validation run", "Stop the current run before starting validation.", parent=self.root
            )
            return
        Validation(self.root, self.begin)

    def begin(self, period=None, settings=None):
        strategy = Strategy(self.graph, self.registry)
        settings = settings or ValidationSettings()
        self.runner.start(strategy, period, settings)
        self.set_state("Initializing...")
        if period:
            if self.validation is None:
                self.validation = ValidationView(self.host, self.stop_validation)
                self.views["Validation"] = self.validation
            self.validation.begin(period, settings)
            self.select_tab("Validation")
            self.indicator.configure(text="●  Loading history")
        else:
            self.started_paper = True
            self.select_mode("Paper")

    def stop_validation(self):
        if self.validation and self.validation.running:
            self.runner.stop()
            self.validation.phase.configure(text="Stopping validation…")
            self.validation.stop_button.configure(state="disabled")
            self.set_state("Cleaning up...")

    def action(self):
        if self.state == "Start":
            try:
                self.begin()
            except ValueError as exc:
                self.report(str(exc))
        elif self.state == "Stop":
            if self.validation and self.validation.running:
                self.stop_validation()
            else:
                self.runner.stop()
                self.set_state("Cleaning up...")

    def set_state(self, state):
        self.state = state
        color = {"Start": t.GREEN, "Stop": "#e96e74"}.get(state, t.LINE)
        self.start_button.configure(
            text=state,
            bg=color,
            fg=t.BG,
            disabledforeground=t.TEXT,
            state="normal" if state in ("Start", "Stop") else "disabled",
        )
        caption = {
            "Start": "Idle",
            "Stop": "Running",
            "Initializing...": "Initializing",
            "Cleaning up...": "Cleaning up",
        }[state]
        self.indicator.configure(text="●  " + caption, fg=t.GREEN if state == "Stop" else t.MUTED)

    def poll(self):
        delay = 60
        for _ in range(150):
            try:
                kind, value = self.runner.events.get_nowait()
            except Empty:
                break
            if kind == "state":
                if value == "Stop" and self.runner.cancel.is_set():
                    continue
                self.set_state(value)
                if value in ("Initializing...", "Cleaning up..."):
                    delay = 200
                    break
            elif kind == "log":
                self.log(*value)
            elif kind == "portfolio":
                self.update_book(*value)
            elif kind == "preview" and not self.started_paper:
                self.update_book("Paper", value)
            elif kind == "validation_book" and self.validation:
                self.validation.update_book(value)
            elif kind == "validation_progress" and self.validation:
                if not self.runner.cancel.is_set():
                    self.validation.update_progress(value)
            elif kind == "validation_end" and self.validation:
                self.validation.finish(*value)
            elif kind == "progress":
                self.indicator.configure(text=value)
            elif kind == "closed":
                for view in self.views.values():
                    if (
                        isinstance(view, PositionView)
                        and view.mode == "Paper"
                        and view.symbol == value.symbol
                        and view.opened == value.opened
                    ):
                        view.chart.set(value.prices, "")
        if self.validation:
            self.validation.refresh_clock()
        if self.closing and not (self.runner.thread and self.runner.thread.is_alive()):
            self.root.destroy()
            return
        self.poll_job = self.root.after(delay, self.poll)

    def close(self):
        self.closing = True
        if self.save_job:
            self.root.after_cancel(self.save_job)
            self.save()
        if self.runner.thread and self.runner.thread.is_alive():
            self.runner.stop()
            self.set_state("Cleaning up...")
        else:
            self.root.destroy()
