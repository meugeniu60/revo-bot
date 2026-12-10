"""Editable strategy graph and compiled evaluation plan shared by both runners."""

import itertools
from dataclasses import asdict, dataclass, field
from math import isfinite
from uuid import uuid4

from .indicators import INTERVALS, MetricUnavailable, Series, fourier_parameters


@dataclass
class Node:
    id: str
    rule: str
    x: float
    y: float
    values: dict
    settings: dict
    expanded: bool = True


@dataclass(frozen=True)
class Edge:
    source: str
    output: str
    target: str
    input: str
    flow: bool = False


@dataclass
class Graph:
    nodes: dict = field(default_factory=dict)
    edges: list = field(default_factory=list)
    interval_minutes: int = 5

    def add(self, rule, x, y, defaults=None):
        inputs, settings = defaults or (rule.inputs, rule.settings)
        node = Node(uuid4().hex, rule.key, x, y, inputs.copy(), settings.copy())
        self.nodes[node.id] = node
        return node

    def remove(self, nid):
        del self.nodes[nid]
        self.edges = [e for e in self.edges if nid not in (e.source, e.target)]

    def connect(self, edge, registry):
        if edge.source == edge.target:
            raise ValueError("A block cannot connect to itself.")
        a = registry[self.nodes[edge.source].rule]
        b = registry[self.nodes[edge.target].rule]
        if edge.flow:
            if a.kind not in ("Buy", "Sell") or b.kind not in ("Buy", "Sell") or (a.kind == "Sell" and b.kind != "Sell"):
                raise ValueError("Buy checks lead to buy or sell rules. Sell rules lead to other sell rules.")
            if any(e.flow and e.source == edge.source for e in self.edges):
                raise ValueError("Remove the existing Next connection first.")
        elif edge.output not in a.outputs or edge.input not in b.inputs:
            raise ValueError("Connect an output to an input.")
        elif a.output_types.get(edge.output, "scalar") != b.input_types.get(edge.input, "scalar"):
            raise ValueError("Connect matching port types: scalar, series or harmonics.")
        elif any(not e.flow and e.target == edge.target and e.input == edge.input for e in self.edges):
            raise ValueError("This input already has a connection.")
        pending = [edge.target]
        seen = set()
        while pending:
            current = pending.pop()
            if current == edge.source:
                raise ValueError("This connection would create a cycle.")
            if current not in seen:
                seen.add(current)
                pending.extend(e.target for e in self.edges if e.source == current and e.flow == edge.flow)
        self.edges.append(edge)

    def dump(self):
        return {"nodes": [asdict(n) for n in self.nodes.values()], "edges": [asdict(e) for e in self.edges],
                "interval_minutes": self.interval_minutes}

    @classmethod
    def load(cls, data, registry):
        interval = data.get("interval_minutes", 5)
        if interval not in INTERVALS:
            raise ValueError(f"Indicator interval in minutes must be one of {INTERVALS}")
        graph = cls(interval_minutes=int(interval))
        for item in data["nodes"]:
            node = Node(**item)
            rule = registry[node.rule]
            node.values = {k: None if rule.input_types.get(k, "scalar") != "scalar" else float(node.values.get(k, v))
                           for k, v in rule.inputs.items()}
            node.settings = {k: float(node.settings.get(k, v)) for k, v in rule.settings.items()}
            scalars = [v for k, v in node.values.items() if rule.input_types.get(k, "scalar") == "scalar"]
            if not all(map(isfinite, (node.x, node.y, *scalars, *node.settings.values()))):
                raise ValueError("Block coordinates and parameters must be finite.")
            graph.nodes[node.id] = node
        for item in data["edges"]:
            graph.connect(Edge(**item), registry)
        return graph

    @classmethod
    def starter(cls, registry):
        graph = cls()
        nodes = [
            graph.add(registry[key], x, y)
            for key, x, y in (
                ("momentum", 40, 56),
                ("floor", 340, 56),
                ("profit", 340, 280),
                ("loss", 640, 280),
            )
        ]
        for a, b in itertools.pairwise(nodes):
            graph.connect(Edge(a.id, "", b.id, "", True), registry)
        return graph


class Strategy:
    def __init__(self, graph, registry):
        self.graph = Graph.load(graph.dump(), registry)
        self.registry = registry.copy()
        for node in self.graph.nodes.values():
            if node.rule in ("fourier_price", "fourier"):
                fourier_parameters(*(node.settings[k] for k in ("Window", "Harmonics", "Horizon")))
            if self.registry[node.rule].kind == "Variables":
                minutes = node.settings.get("Interval min", 0)
                if int(minutes) != minutes or not 0 <= minutes <= 1440:
                    raise ValueError("Series interval must be 0 (strategy default) or 1–1440 whole minutes")
        flow = {e.source: e.target for e in graph.edges if e.flow}
        self.wires = {(e.target, e.input): (e.source, e.output) for e in graph.edges if not e.flow}
        self.chains = []
        targets = set(flow.values())
        for nid, node in graph.nodes.items():
            if registry[node.rule].kind != "Buy" or nid in targets:
                continue
            buys, sells = [], []
            while nid:
                kind = registry[graph.nodes[nid].rule].kind
                (buys if kind == "Buy" else sells).append(nid)
                nid = flow.get(nid)
            self.chains.append((buys, sells))
        if not self.chains:
            raise ValueError("Place at least one buy rule on the planner.")
        dependencies = {nid for chain in self.chains for checks in chain for nid in checks}
        pending = list(dependencies)
        while pending:
            nid = pending.pop()
            for name in graph.nodes[nid].values:
                wire = self.wires.get((nid, name))
                if wire and wire[0] not in dependencies:
                    dependencies.add(wire[0])
                    pending.append(wire[0])
        self.metric_intervals = set()
        for nid in dependencies:
            node = self.graph.nodes[nid]
            rule = self.registry[node.rule]
            if rule.uses_metrics:
                minutes = node.settings.get("Interval min", 0) if rule.kind == "Variables" else 0
                self.metric_intervals.add(int(minutes or self.graph.interval_minutes))
        self.uses_metrics = bool(self.metric_intervals)

    def evaluator(self, ctx):
        cache = {}

        def evaluate(nid):
            if nid not in cache:
                node = self.graph.nodes[nid]
                rule = self.registry[node.rule]
                values = node.values.copy()
                try:
                    for name in values:
                        wire = self.wires.get((nid, name))
                        if wire:
                            values[name] = evaluate(wire[0])[1][wire[1]]
                        elif rule.input_types.get(name, "scalar") != "scalar":
                            raise MetricUnavailable()
                        if values[name] is None:
                            raise MetricUnavailable()
                    outputs = {}
                    result = rule.check(ctx, values, node.settings.copy(), outputs)
                    if type(result) is not bool:
                        raise ValueError("check() must return a bool")
                    for name in rule.outputs:
                        value = outputs[name]
                        if value is None and rule.kind == "Math" and (rule.uses_metrics or node.rule == "derivative"):
                            continue
                        kind = rule.output_types.get(name, "scalar")
                        if kind == "series":
                            if not isinstance(value, tuple):
                                raise ValueError(f"{name} must be a tuple of samples")
                            if not isinstance(value, Series):
                                outputs[name] = Series(value, self.graph.interval_minutes * 60)
                        elif kind == "harmonics":
                            if not isinstance(value, tuple) or not all(
                                isinstance(h, tuple) and len(h) == 3 and all(map(isfinite, h)) for h in value
                            ):
                                raise ValueError(f"{name} must contain harmonic triples")
                        elif not isfinite(value):
                            raise ValueError(f"{name} must be a finite number")
                    cache[nid] = (result, outputs)
                except MetricUnavailable:
                    cache[nid] = (False, dict.fromkeys(rule.outputs))
                except Exception as exc:
                    raise ValueError(f"{rule.name} on {ctx.symbol}: {exc}") from exc
            return cache[nid]

        return evaluate

    def entry(self, ctx):
        evaluate = self.evaluator(ctx)
        for buys, sells in self.chains:
            if all(evaluate(nid)[0] for nid in buys):
                return sells
        return None

    def exit(self, ctx, sells):
        evaluate = self.evaluator(ctx)
        return any(evaluate(nid)[0] for nid in sells)
