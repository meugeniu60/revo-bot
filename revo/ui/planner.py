import math
import tkinter as tk

from ..graph import Edge
from ..indicators import INTERVALS
from . import theme as t


def numeric(parent, initial, setter, width=8):
    var = tk.StringVar(parent, value=f"{initial:g}")
    field = t.entry(parent, textvariable=var, width=width)
    last = [initial]

    def edit(*_):
        try:
            value = float(var.get())
            if not math.isfinite(value):
                raise ValueError
            last[0] = value
            setter(value)
            field.configure(highlightbackground=t.LINE, highlightcolor=t.ORANGE)
        except ValueError:
            field.configure(highlightbackground=t.RED, highlightcolor=t.RED)

    var.trace_add("write", edit)
    field.bind("<FocusOut>", lambda _: var.set(f"{last[0]:g}"))
    field.bind("<Return>", lambda _: parent.focus_set())
    return field


class Planner(tk.Frame):
    WIDTH = 206

    def __init__(self, parent, graph, registry, changed, report, new_rule):
        super().__init__(parent, bg=t.LINE)
        self.graph, self.registry = graph, registry
        self.changed, self.report = changed, report
        self.selected = None
        self.category = "Buy"
        self.open_defaults = set()
        self.defaults = {}
        self.drag = None
        self.entries = []
        self.ports = {}
        self.actions = {}
        self.grid_size = None
        self.grid_image = None
        self.scale = 1.0
        self.offset = [0, 0]
        self.first_fit = True
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        workspace = t.frame(self)
        workspace.grid(row=0, column=0, sticky="nsew")
        header = t.frame(workspace)
        header.pack(fill="x", padx=20, pady=12)
        t.label(header, "Rule planner", 19, bold=True).pack(side="left")
        self.count = t.label(header, size=9, color=t.MUTED)
        self.count.pack(side="left", padx=14, anchor="s", pady=5)
        self.interval = tk.IntVar(self, value=graph.interval_minutes)
        t.label(header, "Indicators (min)", 9, t.MUTED).pack(side="left")
        selector = tk.OptionMenu(header, self.interval, *INTERVALS, command=self.set_interval)
        selector.configure(bg=t.CARD, fg=t.TEXT, highlightthickness=0, relief="flat")
        selector.pack(side="left", padx=4)
        t.button(header, "Fit", self.fit, bg=t.CARD, padx=10).pack(side="right")
        t.button(header, "+", lambda: self.zoom(1.15), bg=t.CARD, width=3).pack(side="right", padx=(0, 2))
        t.button(header, "−", lambda: self.zoom(1 / 1.15), bg=t.CARD, width=3).pack(side="right", padx=(0, 2))
        self.c = tk.Canvas(workspace, bg=t.BG, highlightthickness=0, takefocus=True)
        self.c.pack(fill="both", expand=True)
        hintbar = t.frame(workspace)
        hintbar.pack(fill="x")
        self.hint = t.label(
            hintbar,
            "Drag a port to connect   ·   Right-click a wire to remove   ·   Drag the grid to pan",
            9,
            t.MUTED,
        )
        self.hint.pack(side="left", padx=16, pady=5)
        self.percent = t.label(hintbar, mono=True, size=9, color=t.DIM)
        self.percent.pack(side="right", padx=12)
        self.toolbox = t.frame(self, width=264)
        self.toolbox.grid(row=0, column=1, sticky="nsew", padx=(1, 0))
        self.toolbox.pack_propagate(False)
        h = t.frame(self.toolbox)
        h.pack(fill="x", padx=15, pady=(18, 12))
        t.label(h, "Toolbox", 15, bold=True).pack(side="left")
        t.button(h, "+ New", new_rule, color=t.ORANGE).pack(side="right")
        self.cats = t.frame(self.toolbox)
        self.cats.pack(fill="x", padx=12)
        self.list = t.ScrollArea(self.toolbox)
        self.list.pack(fill="both", expand=True, pady=(12, 0))
        t.label(self.toolbox, "Drag a block onto the planner", 9, t.MUTED).pack(pady=10)
        self.build_tools()
        self.c.bind("<Configure>", self.resize)
        self.c.bind("<Button-1>", self.press)
        self.c.bind("<B1-Motion>", self.motion)
        self.c.bind("<ButtonRelease-1>", self.release)
        self.c.bind("<Button-3>", self.context)
        self.c.bind("<Delete>", lambda _: self.delete_selected())
        self.c.bind("<MouseWheel>", lambda e: self.zoom(1.12 if e.delta > 0 else 1 / 1.12, e.x, e.y))

    def set_interval(self, value):
        self.graph.interval_minutes = int(value)
        self.changed()

    def build_tools(self):
        for area in (self.cats, self.list.body):
            for child in area.winfo_children():
                child.destroy()
        for kind in ("Buy", "Sell", "Math", "Variables"):
            active = self.category == kind
            t.button(
                self.cats,
                kind,
                lambda k=kind: self.change_category(k),
                bg=t.CARD if active else t.PANEL,
                color=t.COLORS[kind] if active else t.MUTED,
                pady=5,
            ).pack(side="left", expand=True, fill="x", padx=1)
        for rule in self.registry.values():
            if rule.kind != self.category or not rule.listed:
                continue
            box = t.frame(self.list.body, t.CARD, highlightthickness=1, highlightbackground=t.LINE)
            box.pack(fill="x", padx=(12, 4), pady=(0, 8))
            top = t.frame(box, t.CARD)
            top.pack(fill="x", padx=8, pady=(6, 2))
            grip = t.label(top, "⠿", 14, t.DIM)
            grip.pack(side="left", padx=(0, 6))
            title = t.label(top, rule.name, 10, bold=True)
            title.pack(side="left")
            t.button(
                top,
                "▴" if rule.key in self.open_defaults else "▾",
                lambda k=rule.key: self.toggle_default(k),
                width=2,
            ).pack(side="right")
            desc = t.label(box, rule.description, 9, t.MUTED, wraplength=211, justify="left")
            desc.pack(anchor="w", padx=12, pady=(0, 9))
            for w in (box, top, grip, title, desc):
                w.configure(cursor="hand2")
                w.bind("<ButtonPress-1>", lambda e, r=rule: self.tool_start(r))
                w.bind("<ButtonRelease-1>", self.tool_drop)
            defaults = self.defaults.setdefault(rule.key, (rule.inputs.copy(), rule.settings.copy()))
            if rule.key in self.open_defaults:
                for values in defaults:
                    for key, value in values.items():
                        if values is defaults[0] and rule.input_types.get(key, "scalar") != "scalar":
                            continue
                        row = t.frame(box, t.CARD)
                        row.pack(fill="x", padx=12, pady=(0, 7))
                        t.label(row, key, 9).pack(side="left")
                        numeric(row, value, lambda v, d=values, k=key: d.update({k: v})).pack(side="right")

    def change_category(self, kind):
        self.category = kind
        self.build_tools()
        self.list.canvas.yview_moveto(0)

    def toggle_default(self, key):
        self.open_defaults.symmetric_difference_update({key})
        self.build_tools()

    def tool_start(self, rule):
        self.drag = ("tool", rule)
        self.hint.configure(text=f"Drop {rule.name} on the grid")

    def tool_drop(self, event):
        if self.drag and self.drag[0] == "tool":
            rule = self.drag[1]
            x, y = event.x_root - self.c.winfo_rootx(), event.y_root - self.c.winfo_rooty()
            if 0 <= x < self.c.winfo_width() and 0 <= y < self.c.winfo_height():
                world = self.world(x, y)
                self.selected = self.graph.add(rule, *world, self.defaults[rule.key]).id
                self.changed()
            self.drag = None
            self.hint.configure(
                text="Drag a port to connect   ·   Right-click a wire to remove   ·   Drag the grid to pan"
            )
            self.draw()

    def world(self, x, y):
        return (x - self.offset[0]) / self.scale, (y - self.offset[1]) / self.scale

    def screen(self, x, y):
        return x * self.scale + self.offset[0], y * self.scale + self.offset[1]

    def height(self, n):
        r = self.registry[n.rule]
        return (
            62
            + (25 if r.kind in ("Buy", "Sell") else 0)
            + max(len(r.inputs), len(r.outputs)) * 30
            + (len(n.settings) * 28 if n.expanded else 0)
        )

    def resize(self, event):
        if self.first_fit and event.width > 100:
            self.first_fit = False
            self.fit()
        else:
            self.draw()

    def fit(self):
        nodes = list(self.graph.nodes.values())
        if nodes:
            left, top = min(n.x for n in nodes), min(n.y for n in nodes)
            w = max(n.x + self.WIDTH for n in nodes) - left
            h = max(n.y + self.height(n) for n in nodes) - top
            cw, ch = self.c.winfo_width(), self.c.winfo_height()
            self.scale = max(0.25, min(1.2, (cw - 70) / w, (ch - 65) / h))
            self.offset = [
                (cw - w * self.scale) / 2 - left * self.scale,
                (ch - h * self.scale) / 2 - top * self.scale,
            ]
        self.draw()

    def zoom(self, factor, x=None, y=None):
        if x is None:
            x, y = self.c.winfo_width() / 2, self.c.winfo_height() / 2
        wx, wy = self.world(x, y)
        self.scale = max(0.25, min(2, self.scale * factor))
        self.offset = [x - wx * self.scale, y - wy * self.scale]
        self.draw()

    def draw(self):
        for entry in self.entries:
            entry.destroy()
        self.entries.clear()
        self.c.delete("all")
        self.actions.clear()
        self.ports.clear()
        step = max(15, int(25 * self.scale))
        # A single tiled image keeps the dot spacing consistent on Windows and X11.
        size = (self.c.winfo_width() + step, self.c.winfo_height() + step, step)
        if size != self.grid_size:
            w, h, _ = size
            tile = tk.PhotoImage(master=self.c, width=step, height=step)
            tile.put("#363d46", to=(0, 0, 1, 1))
            self.grid_image = tk.PhotoImage(master=self.c, width=w, height=h)
            self.c.tk.call(str(self.grid_image), "copy", str(tile), "-to", 0, 0, w, h)
            self.grid_size = size
        self.c.create_image(
            int(self.offset[0]) % step - step,
            int(self.offset[1]) % step - step,
            image=self.grid_image,
            anchor="nw",
        )
        for n in self.graph.nodes.values():
            self.draw_node(n)
        for e in self.graph.edges:
            start = self.ports[(e.source, "out", e.output, e.flow)]
            end = self.ports[(e.target, "in", e.input, e.flow)]
            item = self.wire(start, end, self.port_color((e.source, "out", e.output, e.flow)))
            self.actions[item] = ("edge", e)
            self.c.tag_lower(item, "node")
        self.count.configure(text=f"{len(self.graph.nodes)} blocks   /   {len(self.graph.edges)} connections")
        self.percent.configure(text=f"{self.scale:.0%}")

    def port_color(self, key, scalar=t.RED):
        nid, side, name, flow = key
        rule = self.registry[self.graph.nodes[nid].rule]
        types = rule.input_types if side == "in" else rule.output_types
        return scalar if flow else {"series": t.BLUE, "harmonics": t.PURPLE}.get(types.get(name), scalar)

    def wire(self, start, end, color=t.RED):
        x, y = start
        X, Y = end
        bend = max(34 * self.scale, abs(X - x) * 0.48)
        if X <= x and abs(Y - y) > 40 * self.scale:
            # Route around the ends of vertically stacked cards.
            m = (y + Y) / 2
            points = [
                x,
                y,
                x + 24 * self.scale,
                y,
                x + 30 * self.scale,
                m,
                (x + X) / 2,
                m,
                X - 30 * self.scale,
                m,
                X - 24 * self.scale,
                Y,
                X,
                Y,
            ]
            return self.c.create_line(*points, smooth=True, splinesteps=20, fill=color, width=2)
        return self.c.create_line(
            x, y, x + bend, y, X - bend, Y, X, Y, smooth="raw", splinesteps=32, fill=color, width=2
        )

    def draw_node(self, n):
        r = self.registry[n.rule]
        s = self.scale
        x, y = self.screen(n.x, n.y)
        w, h = self.WIDTH * s, self.height(n) * s
        color = t.COLORS[r.kind]

        def action(item, value=None):
            self.actions[item] = value or ("node", n.id)
            return item

        def words(dx, dy, value, size=9, fg=t.TEXT, anchor="w", bold=False, cmd=None, mono=False):
            return action(
                self.c.create_text(
                    x + dx * s,
                    y + dy * s,
                    text=value,
                    anchor=anchor,
                    fill=fg,
                    font=(t.MONO if mono else t.FONT, -max(7, round(size * s)), "bold" if bold else "normal"),
                    tags="node",
                ),
                cmd,
            )

        action(
            self.c.create_rectangle(
                x,
                y,
                x + w,
                y + h,
                fill=t.CARD,
                outline=t.ORANGE if self.selected == n.id else "#47505b",
                tags="node",
            )
        )
        action(
            self.c.create_rectangle(x + 1, y + 1, x + 4 * s, y + 45 * s, fill=color, outline="", tags="node")
        )
        words(13, 14, r.kind.upper() + (" RULE" if r.kind in ("Buy", "Sell") else ""), 10, color, bold=True, mono=True)
        words(13, 33, r.name, 15, bold=True)
        words(self.WIDTH - 16, 23, "▴" if n.expanded else "▾", 16, t.MUTED, "center", cmd=("toggle", n.id))
        action(self.c.create_line(x + 1, y + 47 * s, x + w - 1, y + 47 * s, fill=t.LINE, tags="node"))

        def port(side, name, flow, dy):
            px, py = (x if side == "in" else x + w), y + dy * s
            key = (n.id, side, name, flow)
            self.ports[key] = (px, py)
            radius = max(4, 5 * s)
            if flow:
                item = self.c.create_polygon(
                    px - radius,
                    py - radius,
                    px + radius,
                    py,
                    px - radius,
                    py + radius,
                    fill=t.CARD,
                    outline=t.RED,
                    width=2,
                    tags="node",
                )
            else:
                item = self.c.create_oval(
                    px - radius,
                    py - radius,
                    px + radius,
                    py + radius,
                    fill=t.CARD,
                    outline=self.port_color(key, color),
                    width=2,
                    tags="node",
                )
            action(item, ("port", key))

        dy = 65
        if r.kind in ("Buy", "Sell"):
            port("in", "", True, dy)
            port("out", "", True, dy)
            words(12, dy, "Check" if r.kind == "Buy" else "Exit", 11, t.MUTED)
            words(self.WIDTH - 12, dy, "Next", 11, t.MUTED, "e")
            dy += 25
        for i, name in enumerate(r.outputs):
            port("out", name, False, dy + i * 30)
            words(self.WIDTH - 12, dy + i * 30, name, 11, t.MUTED, "e")
        for i, (name, value) in enumerate(n.values.items()):
            row = dy + i * 30
            port("in", name, False, row)
            words(12, row, name, 11, t.MUTED)
            if n.expanded and r.input_types.get(name, "scalar") == "scalar" and not any(
                not e.flow and e.target == n.id and e.input == name for e in self.graph.edges
            ):
                self.number(n.values, name, x + 93 * s, y + row * s, s)
        dy += 30 * max(len(r.inputs), len(r.outputs))
        if n.expanded:
            for i, name in enumerate(n.settings):
                words(12, dy + i * 28, name, 12, t.MUTED)
                self.number(n.settings, name, x + (self.WIDTH - 38) * s, y + (dy + i * 28) * s, s)

    def number(self, values, key, x, y, scale):
        def set_value(value):
            if value != values[key]:
                values[key] = value
                self.changed()

        field = numeric(self.c, values[key], set_value)
        field.configure(font=(t.MONO, -max(7, round(11 * scale))), justify="center")
        self.entries.append(field)
        self.c.create_window(x, y, window=field, width=42 * scale, height=max(12, 19 * scale), tags="node")

    def hit(self, x, y):
        for item in reversed(self.c.find_overlapping(x - 3, y - 3, x + 3, y + 3)):
            if item in self.actions:
                return self.actions[item]
        return None

    def press(self, e):
        self.c.focus_set()
        hit = self.hit(e.x, e.y)
        if hit and hit[0] == "port":
            self.drag = hit
        elif hit and hit[0] == "toggle":
            n = self.graph.nodes[hit[1]]
            n.expanded = not n.expanded
            self.changed()
            self.draw()
        elif hit and hit[0] == "node":
            self.selected = hit[1]
            self.drag = ("move", self.selected, *self.world(e.x, e.y))
            self.draw()
        else:
            self.selected = None
            self.drag = ("pan", e.x, e.y, *self.offset)
            self.draw()

    def motion(self, e):
        if not self.drag:
            return
        mode, *args = self.drag
        if mode == "move":
            n = self.graph.nodes[args[0]]
            wx, wy = self.world(e.x, e.y)
            n.x += wx - args[1]
            n.y += wy - args[2]
            self.drag = (mode, n.id, wx, wy)
            self.draw()
        elif mode == "pan":
            self.offset = [args[2] + e.x - args[0], args[3] + e.y - args[1]]
            self.draw()
        elif mode == "port":
            self.c.delete("preview")
            item = self.wire(self.ports[args[0]], (e.x, e.y), self.port_color(args[0]))
            self.c.addtag_withtag("preview", item)

    def release(self, e):
        if self.drag and self.drag[0] == "port":
            self.c.delete("preview")
            a = self.drag[1]
            hit = self.hit(e.x, e.y)
            if hit and hit[0] == "port":
                b = hit[1]
                if a[1] == "in":
                    a, b = b, a
                try:
                    if a[1] != "out" or b[1] != "in" or a[3] != b[3]:
                        raise ValueError("Connect matching ports on opposite sides.")
                    self.graph.connect(Edge(a[0], a[2], b[0], b[2], a[3]), self.registry)
                    self.changed()
                except ValueError as exc:
                    self.report(str(exc))
            self.draw()
        elif self.drag and self.drag[0] == "move":
            self.changed()
        self.drag = None

    def context(self, e):
        hit = self.hit(e.x, e.y)
        if hit and hit[0] == "edge":
            self.graph.edges.remove(hit[1])
            self.changed()
            self.draw()
        elif hit and hit[0] == "node":
            self.selected = hit[1]
            menu = tk.Menu(self, tearoff=False)
            menu.add_command(label="Delete block", command=self.delete_selected)
            menu.tk_popup(e.x_root, e.y_root)

    def delete_selected(self):
        if self.selected in self.graph.nodes:
            self.graph.remove(self.selected)
            self.selected = None
            self.changed()
            self.draw()
