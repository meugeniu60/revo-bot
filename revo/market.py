"""Read-only Revolut X public market adapter."""

import json
import math
import os
import time
from dataclasses import dataclass
from threading import Lock
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Quote:
    last: float
    bid: float
    ask: float


@dataclass
class TradeBar:
    volume: float = 0.0
    count: int | None = 0
    close: float | None = None
    last_trade: tuple = ()


class RevolutMarket:
    def __init__(self, cancel):
        self.cancel = cancel
        self.region = os.environ.get("REVO_REGION", "EEA")
        self.next_request = 0.0
        self.rate_lock = Lock()
        self.progress = None

    def wait_for_request(self):
        while not self.cancel.is_set():
            with self.rate_lock:
                now = time.monotonic()
                delay = self.next_request - now
                if delay <= 0:
                    self.next_request = now + 1.05
                    return
            self.cancel.wait(delay)
        raise Cancelled()

    def request(self, path, **params):
        query = urlencode(dict(region=self.region, **params))
        url = f"https://revx.revolut.com/api/1.0/public/{path}?{query}"
        for attempt in range(3):
            self.wait_for_request()
            try:
                with urlopen(Request(url, headers={"User-Agent": "RevoStudio/1"}), timeout=10) as response:
                    return json.load(response)
            except HTTPError as exc:
                if exc.code != 429 or attempt == 2:
                    raise
                delay = float(exc.headers.get("Retry-After", "1000")) / 1000
                with self.rate_lock:
                    self.next_request = max(self.next_request, time.monotonic() + max(1.05, delay))

    def symbols(self):
        """Discover the replay universe without requiring usable live bid/ask prices."""
        data = self.request("tickers")
        symbols = sorted({row["symbol"].replace("-", "/") for row in data["data"]
                          if row["symbol"].replace("-", "/").endswith("/USD")})
        if not symbols:
            raise ValueError(f"No USD markets available in {self.region}.")
        return symbols

    def quotes(self):
        data = self.request("tickers")
        result = {}
        for row in data["data"]:
            symbol = row["symbol"].replace("-", "/")
            if not symbol.endswith("/USD"):
                continue
            try:
                prices = [float(row[key]) for key in ("last_price", "bid", "ask")]
            except (TypeError, ValueError, KeyError):
                continue
            if all(p > 0 and math.isfinite(p) for p in prices) and prices[1] <= prices[2]:
                result[symbol] = Quote(*prices)
        if not result:
            raise ValueError(f"No USD quotes available in {self.region}.")
        return data["metadata"]["timestamp"] / 1000, result

    def history(self, symbol, start, end, interval, *, with_volume=False):
        """Completed candles; optionally include base-asset volume for indicators."""
        path = "candles/" + quote(symbol.replace("/", "-"), safe="")
        cursor = start
        step = interval * 60
        while cursor < end:
            if self.cancel.is_set():
                raise Cancelled()
            boundary = min(end, cursor + 200 * step)
            data = self.request(
                path, interval=interval, since=int(cursor * 1000), until=int(boundary * 1000) - 1
            )
            for bar in sorted(data["data"], key=lambda bar: bar["start"]):
                if self.cancel.is_set():
                    raise Cancelled()
                opened = bar["start"] / 1000
                price = float(bar["close"])
                if (
                    cursor <= opened < boundary
                    and opened + step <= end
                    and math.isfinite(price)
                    and price > 0
                ):
                    if with_volume:
                        volume = float(bar["volume"])
                        if not math.isfinite(volume) or volume < 0:
                            raise ValueError(f"Invalid candle volume for {symbol}")
                        yield opened + step, price, volume
                    else:
                        yield opened + step, price
            cursor = boundary

    def trade_bars(self, start, end, seconds):
        """Aggregate a fully paged [start, end) UTC range of at most one day."""
        if not 0 < end - start <= 86400:
            raise ValueError("A trade history request must span at most one day")
        params = dict(start_date=int(start * 1000), end_date=int(end * 1000) - 1, limit=100)
        bars, seen_trades, cursors = {}, set(), set()
        pages = 0
        while True:
            response = self.request("trades/all", **params)
            pages += 1
            for trade in response["data"]:
                stamp = int(trade["timestamp"])
                if not params["start_date"] <= stamp <= params["end_date"] or trade["region"] != self.region:
                    continue
                symbol = trade["symbol"].replace("-", "/")
                trade_id = trade["id"]
                identity = (symbol, trade_id)
                if not symbol.endswith("/USD") or identity in seen_trades:
                    continue
                price, quantity = float(trade["price"]), float(trade["quantity"])
                if not (math.isfinite(price) and price > 0 and math.isfinite(quantity) and quantity > 0):
                    raise ValueError(f"Invalid public trade for {symbol}")
                seen_trades.add(identity)
                closed = (stamp // (seconds * 1000) + 1) * seconds
                bar = bars.setdefault(closed, {}).setdefault(symbol, TradeBar())
                bar.volume += quantity
                bar.count += 1
                # The API timestamps have millisecond resolution. Break exact ties consistently.
                if (stamp, trade_id) > bar.last_trade:
                    bar.last_trade = (stamp, trade_id)
                    bar.close = price
            if self.progress:
                self.progress(f"Loading transaction history · {pages} pages · {len(seen_trades):,} trades")
            cursor = response["metadata"].get("next_cursor")
            if not cursor:
                return bars
            if cursor in cursors:
                raise ValueError("Repeated cursor in public trade history")
            params["cursor"] = cursor
            cursors.add(cursor)
