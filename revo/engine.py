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
from .validation import ValidationSettings, ValidationProgress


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


class EvaluationBook:
    def __init__(self):
        self.positions = {}
        self.previous = {}
        self.marks = {}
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

    def evaluate(self, stamp, quotes, strategy):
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
        return buys, sells


class Portfolio(EvaluationBook):
    def __init__(self, cash=10_000.0, stake=100.0):
        super().__init__()
        self.initial = self.cash = cash
        self.stake = stake
        self.history = []
        self.days = {}
        self.fills = 0

    def tick(self, stamp, quotes, strategy, log):
        closed = []
        buys, sells = self.evaluate(stamp, quotes, strategy)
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


class ValidationPortfolio(EvaluationBook):
    """One R per entry, without a cash budget or reinvestment of returns."""

    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings or ValidationSettings()
        self.closed = 0
        self.closed_multipliers = []
        self.buy_fees = self.sell_fees = 0.0
        self.realized_r = 0.0
        self.history = []

    def tick(self, stamp, quotes, strategy):
        buys, sells = self.evaluate(stamp, quotes, strategy)
        if not self.history:
            self.history.append((stamp, 0.0))
        for symbol, quote in sorted(quotes.items()):
            self.previous[symbol] = quote.last
            self.marks[symbol] = quote.bid
            pos = self.positions.get(symbol)
            if pos:
                if symbol in sells:
                    multiplier = quote.bid / pos.entry
                    proceeds, fee = self.settings.sale(multiplier)
                    self.realized_r += proceeds / self.settings.risk - 1
                    self.sell_fees += fee
                    self.closed_multipliers.append(multiplier)
                    self.closed += 1
                    del self.positions[symbol]
            elif symbol in buys:
                fee = self.settings.buy_fee
                self.positions[symbol] = Position(
                    symbol, stamp, quote.ask, (1 - fee / self.settings.risk) / quote.ask,
                    buys[symbol], strategy, [],
                )
                self.buy_fees += fee
        append_point(self.history, (stamp, self.realized_r))

    def snapshot(self, include_trades=True):
        unrealized = sum(p.units * self.marks[s] - 1 for s, p in self.positions.items())
        result = dict(active=len(self.positions), closed=self.closed, realized_r=self.realized_r,
                      unrealized_r=unrealized, history=self.history.copy(),
                      buy_fees=self.buy_fees, sell_fees=self.sell_fees)
        if include_trades:
            result["closed_multipliers"] = self.closed_multipliers.copy()
            result["active_multipliers"] = [self.marks[s] / p.entry for s, p in self.positions.items()]
        return result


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

    def start(self, strategy, period=None, settings=None):
        if self.thread and self.thread.is_alive():
            raise ValueError("A run is already active.")
        self.cancel = Event()
        self.thread = Thread(target=self._work, args=(strategy, period, settings), daemon=True, name="revo-worker")
        self.emit("state", "Initializing...")
        self.thread.start()

    def stop(self):
        self.cancel.set()
        self.emit("state", "Cleaning up...")

    def _work(self, strategy, period, settings=None):
        progress = ValidationProgress(self.emit) if period else None
        try:
            if progress:
                progress.update(force=True)
            market = self.market_factory(self.cancel)
            if self.ledger and not period:
                self.paper = self.ledger.load(strategy.registry)
                self.emit("portfolio", ("Paper", self.paper.snapshot()))
            self.log("Info", "Market", "Connecting to Revolut X.")
            if period:
                symbols = market.symbols()
                if self.cancel.is_set():
                    raise Cancelled()
                self.log("Info", "Market", f"Loading candle history for {len(symbols)} USD markets.")
                self.emit("state", "Stop")
                self._validate(market, strategy, symbols, *period, settings=settings, progress=progress)
                self.emit("validation_end", ("Completed", "Validation complete"))
            else:
                stamp, quotes = market.quotes()
                if self.cancel.is_set():
                    raise Cancelled()
                self.log("Info", "Market", f"Received {len(quotes)} USD markets.")
                self.emit("state", "Stop")
                self._live(market, strategy, stamp, quotes)
        except Cancelled:
            if period:
                self.emit("validation_end", ("Cancelled", "Cancelled — results are partial"))
            self.log("Info", "Engine", "Run cancelled.")
        except Exception as exc:
            if period:
                self.emit("validation_end", ("Failed", str(exc)))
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

    def _replay_quotes(self, market, symbols, start, end, interval, loaded=None, with_volume=False):
        by_time = {}
        for i, symbol in enumerate(symbols, 1):
            if self.cancel.is_set():
                raise Cancelled()
            if loaded:
                loaded(i - 1, f"Loading {symbol} · {i}/{len(symbols)} markets")
            options = {"with_volume": True} if with_volume else {}
            for candle in market.history(symbol, start, end, interval, **options):
                stamp, price = candle[:2]
                if start < stamp <= end:
                    by_time.setdefault(stamp, {})[symbol] = candle
            if loaded:
                loaded(i, f"Loaded {symbol} · {i}/{len(symbols)} markets")
        for stamp in sorted(by_time):
            candles = by_time[stamp]
            marks = {symbol: Quote(row[1], row[1], row[1]) for symbol, row in candles.items()}
            bars = {symbol: TradeBar(row[2], None, row[1]) for symbol, row in candles.items()} if with_volume else {}
            yield stamp, marks, bars

    def _validate(self, market, strategy, symbols, start, end, settings=None, progress=None):
        book = ValidationPortfolio(settings)
        progress = progress or ValidationProgress(self.emit)
        self.emit("validation_book", book.snapshot())
        try:
            self._run_validation(market, strategy, symbols, start, end, book, progress)
        finally:
            # Keep the last fully applied tick even on cancellation or a rule failure.
            self.emit("validation_book", book.snapshot())

    def _run_validation(self, market, strategy, symbols, start, end, book, progress):
        execution = strategy.graph.interval_minutes if strategy.uses_metrics else (
            60 if end - start <= 31 * 86400 else 1440
        )
        intervals = sorted(strategy.metric_intervals)
        common = gcd(execution, *intervals)
        interval = max(m for m in (1, 5, 15, 30, 60, 240, 1440) if common % m == 0)
        seconds = interval * 60
        symbols = sorted(symbols)
        first_open = ceil(start / seconds) * seconds
        totals = {m: {} for m in intervals}
        periods = 0
        last_snapshot = time.monotonic()
        run_duration = max(1, end - first_open)
        if intervals:
            self.log("Warning", "Validation", "Candle replay provides price and volume only. "
                     "Transaction-count inputs are unavailable; dependent checks are skipped.")
        for page in range(first_open, int(end), 200 * seconds):
            page_end = min(page + 200 * seconds, end)
            offset = (page - first_open) / run_duration
            weight = (page_end - page) / run_duration

            def loaded(count, message):
                progress.update(offset + weight * 0.5 * count / max(1, len(symbols)), message)

            for stamp, marks, bars in self._replay_quotes(
                market, symbols, page, page_end, interval, loaded, bool(intervals)
            ):
                if self.cancel.is_set():
                    raise Cancelled()
                for minutes in intervals:
                    duration = minutes * 60
                    boundary = ceil(stamp / duration) * duration
                    completed = {}
                    for symbol, bar in bars.items():
                        old_boundary, count, volume = totals[minutes].get(symbol, (0, 0, 0.0))
                        if old_boundary != boundary:
                            count, volume = 0, 0.0
                        count, volume = count + 1, volume + bar.volume
                        totals[minutes][symbol] = (boundary, count, volume)
                        # Require every source candle; gaps are not zero-volume candles.
                        if stamp == boundary and count == duration // seconds:
                            completed[symbol] = TradeBar(volume, None, bar.close)
                    if stamp == boundary:
                        book.complete_interval(minutes, stamp, completed, completed)
                if stamp % (execution * 60) == 0 and stamp >= first_open + execution * 60:
                    book.tick(stamp, marks, strategy)
                    periods += 1
                replayed = (stamp - page) / (page_end - page)
                progress.update(offset + weight * (0.5 + 0.5 * replayed),
                                "Replaying " + datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
                if time.monotonic() - last_snapshot >= 0.5:
                    self.emit("validation_book", book.snapshot(include_trades=False))
                    last_snapshot = time.monotonic()
            progress.update(offset + weight, force=True)
            self.emit("validation_book", book.snapshot(include_trades=False))
        if self.cancel.is_set():
            raise Cancelled()
        if not periods:
            raise ValueError("Revolut X returned no candles for this period.")
        self.log(
            "Info", "Validation", f"Completed {periods} candle periods: {book.closed} closed positions, "
            f"{len(book.positions)} active, {book.realized_r:+.4f} R realized."
        )
