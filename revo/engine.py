"""Paper accounting and cancellable background jobs. Workers only publish events."""

import time
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from queue import Queue
from threading import Event, Thread
from urllib.error import URLError

from .market import Cancelled, Quote, RevolutMarket
from .rules import Context


def append_point(series, point):
    # Keep both ends of a long series, including the original entry point.
    if len(series) >= 3000:
        series[:] = series[:-1000:2] + series[-1000:]
    series.append(point)


@dataclass
class Position:
    symbol: str
    opened: float
    entry: float
    units: float
    exits: list
    strategy: object
    prices: list


class Portfolio:
    def __init__(self, cash=10_000.0, stake=100.0):
        self.initial = self.cash = cash
        self.stake = stake
        self.positions = {}
        self.previous = {}
        self.marks = {}
        self.history = []
        self.days = {}
        self.fills = 0

    def tick(self, stamp, quotes, strategy, log):
        closed = []
        # Evaluate first so a faulty custom check cannot leave a half-applied tick.
        buys, sells = {}, set()
        for symbol, quote in quotes.items():
            pos = self.positions.get(symbol)
            ctx = Context(
                symbol, stamp, quote.last, self.previous.get(symbol, quote.last), pos.entry if pos else 0
            )
            if pos:
                if pos.strategy.exit(ctx, pos.exits):
                    sells.add(symbol)
            else:
                exits = strategy.entry(ctx)
                if exits is not None:
                    buys[symbol] = exits
        if not self.history:
            self.history.append((stamp, self.cash, self.cash))
        for symbol, quote in sorted(quotes.items()):
            self.previous[symbol] = quote.last
            self.marks[symbol] = quote.bid
            pos = self.positions.get(symbol)
            if pos:
                append_point(pos.prices, (stamp, quote.last))
                if symbol in sells:
                    self.cash += quote.bid * pos.units
                    del self.positions[symbol]
                    closed.append(pos)
                    self.fills += 1
                    log(f"Sold {symbol} at {quote.bid:,.8g}")
            elif symbol in buys and self.cash >= self.stake:
                self.positions[symbol] = Position(
                    symbol,
                    stamp,
                    quote.ask,
                    self.stake / quote.ask,
                    buys[symbol],
                    strategy,
                    [(stamp, quote.ask)],
                )
                self.cash -= self.stake
                self.fills += 1
                log(f"Bought {symbol} at {quote.ask:,.8g}")
        equity = self.cash + sum(p.units * self.marks[s] for s, p in self.positions.items())
        append_point(self.history, (stamp, self.cash, equity))
        self.days[datetime.fromtimestamp(stamp, timezone.utc).date()] = equity
        return closed

    def snapshot(self):
        changes = [0.0] * 4
        if self.history:
            day = datetime.fromtimestamp(self.history[-1][0], timezone.utc).date()
            days = sorted(self.days)
            equity = self.history[-1][2]
            changes = []
            for cutoff in (day, day - timedelta(days=day.weekday()), day.replace(day=1), days[0]):
                index = bisect_right(days, cutoff - timedelta(days=1)) - 1
                baseline = self.days[days[index]] if index >= 0 else self.initial
                changes.append((equity / baseline - 1) * 100)
        return {
            "cash": self.cash,
            "history": self.history.copy(),
            "changes": changes,
            "fills": self.fills,
            "positions": {
                s: {
                    "symbol": s,
                    "entry": p.entry,
                    "opened": p.opened,
                    "units": p.units,
                    "last": self.marks[s],
                    "prices": p.prices.copy(),
                }
                for s, p in self.positions.items()
            },
        }


class Runner:
    def __init__(self, market_factory=RevolutMarket, ledger=None):
        self.events = Queue()
        self.market_factory = market_factory
        self.ledger = ledger
        self.paper = Portfolio()
        self.thread = None
        self.cancel = Event()

    def restore_preview(self, registry):
        if not self.ledger or not self.ledger.path.exists():
            return

        def read():
            try:
                # The preview uses its own revision cursor. A run reloads before trading.
                book = type(self.ledger)(self.ledger.path).load(registry)
                self.emit("preview", book.snapshot())
            except Exception as exc:
                self.log("Error", "Paper", f"Could not restore the paper account: {exc}")

        Thread(target=read, daemon=True, name="revo-account-preview").start()

    def emit(self, kind, value):
        self.events.put((kind, value))

    def log(self, level, source, message):
        self.emit("log", (level, source, message))

    def start(self, strategy, period=None):
        if self.thread and self.thread.is_alive():
            raise ValueError("A run is already active.")
        self.cancel = Event()
        self.thread = Thread(target=self._work, args=(strategy, period), daemon=True, name="revo-worker")
        self.emit("state", "Initializing...")
        self.thread.start()

    def stop(self):
        self.cancel.set()
        self.emit("state", "Cleaning up...")

    def _work(self, strategy, period):
        try:
            market = self.market_factory(self.cancel)
            if self.ledger and not period:
                self.paper = self.ledger.load(strategy.registry)
                self.emit("portfolio", ("Paper", self.paper.snapshot()))
            self.log("Info", "Market", "Connecting to Revolut X.")
            stamp, quotes = market.quotes()
            if self.cancel.is_set():
                raise Cancelled()
            self.log("Info", "Market", f"Received {len(quotes)} USD markets.")
            self.emit("state", "Stop")
            if period:
                self._validate(market, strategy, quotes, *period)
            else:
                self._live(market, strategy, stamp, quotes)
        except Cancelled:
            self.log("Info", "Engine", "Run cancelled.")
        except Exception as exc:
            self.log("Error", "Engine", str(exc))
        finally:
            self.emit("state", "Cleaning up...")
            self.log("Info", "Engine", "Worker finished.")
            self.emit("state", "Start")

    def _live(self, market, strategy, stamp, quotes):
        last_stamp = self.paper.history[-1][0] if self.paper.history else 0
        last_save = time.monotonic()
        dirty = False
        while not self.cancel.is_set():
            if stamp > last_stamp:
                fills_before = self.paper.fills
                closed = self.paper.tick(stamp, quotes, strategy, lambda m: self.log("Trade", "Paper", m))
                dirty = True
                if self.ledger and (fills_before != self.paper.fills or time.monotonic() - last_save >= 60):
                    self.ledger.save(self.paper)
                    last_save, dirty = time.monotonic(), False
                for position in closed:
                    self.emit("closed", position)
                self.emit("portfolio", ("Paper", self.paper.snapshot()))
                last_stamp = stamp
            if self.cancel.wait(5):
                break
            try:
                stamp, quotes = market.quotes()
            except (OSError, URLError) as exc:
                self.log("Warning", "Market", f"Quote request failed. Retrying in 5 s. {exc}")
        if self.ledger and dirty:
            self.ledger.save(self.paper)

    def _validate(self, market, strategy, quotes, start, end):
        book = Portfolio()
        interval = 60 if end - start <= 31 * 86400 else 1440
        by_time = {}
        symbols = sorted(quotes)
        for i, symbol in enumerate(symbols, 1):
            if self.cancel.is_set():
                raise Cancelled()
            self.emit("progress", f"Loading {symbol}  ·  {i}/{len(symbols)}")
            for stamp, price in market.history(symbol, start, end, interval):
                by_time.setdefault(stamp, {})[symbol] = Quote(price, price, price)
        if not by_time:
            raise ValueError("Revolut X returned no candles for this period.")
        for stamp in sorted(by_time):
            if self.cancel.is_set():
                raise Cancelled()
            book.tick(stamp, by_time[stamp], strategy, lambda message: None)
        self.emit("portfolio", ("Validation", book.snapshot()))
        self.log(
            "Info", "Validation", f"Completed {len(by_time)} candle periods with {book.fills} paper fills."
        )
