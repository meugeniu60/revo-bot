"""Paper accounting and cancellable background jobs. Workers only publish events."""

import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import ceil, gcd
from queue import Queue
from threading import Event, Thread
from urllib.error import URLError

from .indicators import Metrics
from .market import Cancelled, Quote, RevolutMarket, TradeBar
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
        self.metrics = {}  # interval in minutes -> symbol -> latest completed history
        self.metrics_region = None

    def complete_interval(self, minutes, end, bars, symbols):
        previous = self.metrics.get(minutes, {})
        current = {}
        for symbol in symbols:
            bar = bars.get(symbol) or TradeBar()
            history = previous.get(symbol, Metrics())
            current[symbol] = history.advance(end, minutes * 60, bar.close, bar.volume, bar.count)
        self.metrics[minutes] = current

    def tick(self, stamp, quotes, strategy, log):
        closed = []
        # Evaluate first so a faulty custom check cannot leave a half-applied tick.
        buys, sells = {}, set()
        for symbol, quote in quotes.items():
            pos = self.positions.get(symbol)
            active = pos.strategy if pos else strategy
            snapshots = {}
            for minutes in active.metric_intervals:
                metrics = self.metrics.get(minutes, {}).get(symbol)
                seconds = minutes * 60
                if metrics is not None and metrics.end == int(stamp // seconds) * seconds:
                    snapshots[minutes] = metrics
            ctx = Context(
                symbol, stamp, quote.last, self.previous.get(symbol, quote.last), pos.entry if pos else 0,
                snapshots.get(active.graph.interval_minutes, Metrics()), snapshots,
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


class LiveIndicators:
    """Fetch complete trade pages off the quote thread. Publish only finished intervals."""

    def __init__(self, executor, market, log):
        self.executor = executor
        self.market = market
        self.log = log
        self.pending = {}

    def refresh(self, book, strategy, stamp, quotes):
        active = {strategy, *(p.strategy for p in book.positions.values())}
        intervals = set().union(*(s.metric_intervals for s in active))
        for minutes in book.metrics.keys() - intervals:
            del book.metrics[minutes]
        for minutes, (end, job) in list(self.pending.items()):
            if not job.done():
                continue
            del self.pending[minutes]
            try:
                bars = job.result()
            except (OSError, ValueError) as exc:
                self.log("Warning", "Market", f"{minutes}-minute indicators unavailable: {exc}")
                continue
            if minutes in intervals:
                book.complete_interval(minutes, end, bars.get(end, {}), quotes)
        for minutes in sorted(intervals - self.pending.keys()):
            seconds = minutes * 60
            end = int(stamp // seconds) * seconds
            histories = book.metrics.get(minutes, {})
            if histories and next(iter(histories.values())).end == end:
                continue
            job = self.executor.submit(self.market.trade_bars, end - seconds, end, seconds)
            self.pending[minutes] = end, job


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
        region = getattr(market, "region", None)
        if self.paper.metrics_region != region:
            self.paper.metrics.clear()
            self.paper.metrics_region = region
        # Multiple intervals can page independently through one rate-limited market adapter.
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="revo-indicators") as executor:
            feed = LiveIndicators(executor, self.market_factory(self.cancel), self.log)
            try:
                self._live_quotes(market, strategy, stamp, quotes, feed)
            finally:
                self.cancel.set()

    def _live_quotes(self, market, strategy, stamp, quotes, feed):
        last_stamp = self.paper.history[-1][0] if self.paper.history else 0
        last_save = time.monotonic()
        dirty = False
        while not self.cancel.is_set():
            if stamp > last_stamp:
                feed.refresh(self.paper, strategy, stamp, quotes)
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

    def _replay_quotes(self, market, symbols, start, end, interval):
        by_time = {}
        for i, symbol in enumerate(symbols, 1):
            if self.cancel.is_set():
                raise Cancelled()
            self.emit("progress", f"Loading {symbol}  ·  {i}/{len(symbols)}")
            for stamp, price in market.history(symbol, start, end, interval):
                by_time.setdefault(stamp, {})[symbol] = Quote(price, price, price)
        for stamp in sorted(by_time):
            yield stamp, by_time[stamp]

    def _validate(self, market, strategy, quotes, start, end):
        book = Portfolio()
        interval = 60 if end - start <= 31 * 86400 else 1440
        if strategy.uses_metrics:
            interval = strategy.graph.interval_minutes
        seconds = interval * 60
        symbols = sorted(quotes)
        first_open = ceil(start / seconds) * seconds
        intervals = sorted(strategy.metric_intervals)
        # Every requested boundary must land on a base bucket, including e.g. 2- and 3-minute sources.
        base = gcd(*intervals) * 60 if intervals else seconds
        trade_end = ceil(start / base) * base
        next_close = trade_end + base
        first_full = {m: (ceil(start / (m * 60)) + 1) * m * 60 for m in intervals}
        totals = {m: {} for m in intervals}
        periods = 0
        for page in range(first_open, int(end), 200 * seconds):
            page_end = min(page + 200 * seconds, end)
            for stamp, marks in self._replay_quotes(market, symbols, page, page_end, interval):
                if self.cancel.is_set():
                    raise Cancelled()
                while strategy.uses_metrics and next_close <= stamp:
                    if next_close > trade_end:
                        chunk_start = next_close - base
                        trade_end = min(end, chunk_start + base * max(1, 3600 // base))
                        bars = market.trade_bars(chunk_start, trade_end, base)
                    bucket = bars.get(next_close, {})
                    for minutes in intervals:
                        duration = minutes * 60
                        if next_close <= first_full[minutes] - duration:
                            continue
                        if duration == base:
                            book.complete_interval(minutes, next_close, bucket, symbols)
                            continue
                        for symbol, bar in bucket.items():
                            total = totals[minutes].setdefault(symbol, TradeBar())
                            total.count += bar.count
                            total.volume += bar.volume
                            total.close = bar.close
                        if next_close % duration == 0:
                            book.complete_interval(minutes, next_close, totals[minutes], symbols)
                            totals[minutes] = {}
                    next_close += base
                book.tick(stamp, marks, strategy, lambda message: None)
                periods += 1
        if not periods:
            raise ValueError("Revolut X returned no candles for this period.")
        self.emit("portfolio", ("Validation", book.snapshot()))
        self.log(
            "Info", "Validation", f"Completed {periods} candle periods with {book.fills} paper fills."
        )
