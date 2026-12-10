"""Versioned paper account checkpoints, written and restored by the worker."""

import json
import sqlite3
import zlib
from contextlib import closing
from datetime import date

from .engine import Portfolio, Position
from .graph import Graph, Strategy
from .indicators import Metrics


class PaperLedger:
    def __init__(self, path):
        self.path = path
        self.revision = 0

    def load(self, registry):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, revision INTEGER, payload BLOB)"
            )
            row = db.execute("SELECT revision, payload FROM account WHERE id = 1").fetchone()
        if not row:
            self.revision = 0
            return Portfolio()
        self.revision, payload = row
        data = json.loads(zlib.decompress(payload))
        book = Portfolio(data["initial"], data["stake"])
        book.cash, book.fills = data["cash"], data["fills"]
        book.previous, book.marks = data["previous"], data["marks"]
        book.metrics_region = data.get("metrics_region")
        for minutes, symbols in data.get("metrics", {}).items():
            book.metrics[int(minutes)] = {
                symbol: Metrics(end, int(minutes) * 60, tuple(prices), tuple(volumes), tuple(counts))
                for symbol, (end, prices, volumes, counts) in symbols.items()
            }
        book.history = [tuple(p) for p in data["history"]]
        book.days = {date.fromisoformat(k): v for k, v in data["days"].items()}
        strategies = [Strategy(Graph.load(graph, registry), registry) for graph in data["strategies"]]
        for item in data["positions"]:
            pos = Position(**dict(item, strategy=strategies[item["strategy"]]))
            book.positions[pos.symbol] = pos
        return book

    def save(self, book):
        strategies = {}
        positions = []
        for p in book.positions.values():
            idx = strategies.setdefault(p.strategy, len(strategies))
            positions.append(
                {
                    "symbol": p.symbol,
                    "opened": p.opened,
                    "entry": p.entry,
                    "units": p.units,
                    "exits": p.exits,
                    "strategy": idx,
                    "prices": p.prices,
                }
            )
        data = {
            "initial": book.initial,
            "stake": book.stake,
            "cash": book.cash,
            "fills": book.fills,
            "previous": book.previous,
            "marks": book.marks,
            "metrics": {
                minutes: {s: (m.end, m.prices, m.volumes, m.transactions) for s, m in symbols.items()}
                for minutes, symbols in book.metrics.items()
            },
            "metrics_region": book.metrics_region,
            "history": book.history,
            "days": {k.isoformat(): v for k, v in book.days.items()},
            "positions": positions,
            "strategies": [s.graph.dump() for s in strategies],
        }
        payload = zlib.compress(json.dumps(data, separators=(",", ":"), allow_nan=False).encode(), 1)
        with closing(sqlite3.connect(self.path)) as db, db:
            if self.revision:
                change = db.execute(
                    "UPDATE account SET revision=revision+1, payload=? WHERE id=1 AND revision=?",
                    (payload, self.revision),
                )
            else:
                change = db.execute("INSERT OR IGNORE INTO account VALUES (1, 1, ?)", (payload,))
            if change.rowcount != 1:
                raise ValueError("Another instance updated the paper account. Restart the run to load it.")
        self.revision += 1
