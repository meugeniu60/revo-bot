"""Causal indicators over consecutive, completed UTC trade intervals."""

from dataclasses import dataclass
from functools import lru_cache
from math import cos, fsum, sin, tau


INTERVALS = (1, 5, 15, 60, 1440)  # minutes
MAX_WINDOW = 256
FOURIER_DEFAULTS = {"Window": 32, "Harmonics": 3, "Horizon": 1}


class MetricUnavailable(Exception):
    """This rule needs data that is not available at the evaluation timestamp."""


def fourier_parameters(window, harmonics, horizon):
    for value, name, low, high in (
        (window, "Window", 4, MAX_WINDOW),
        (harmonics, "Harmonics", 1, window // 2),
        (horizon, "Horizon", 1, MAX_WINDOW),
    ):
        if not low <= value <= high or int(value) != value:
            raise ValueError(f"{name} must be a whole number from {low} to {int(high)}")
    return int(window), int(harmonics), int(horizon)


@lru_cache(maxsize=256)
def _basis(n, k):
    angles = [tau * k * i / n for i in range(n)]
    return tuple(map(cos, angles)), tuple(map(sin, angles))


@lru_cache(maxsize=512)
def _fourier(prices, harmonics, horizon):
    n = len(prices)
    center = (n - 1) / 2
    mean = fsum(prices) / n
    sum_squares = n * (n * n - 1) / 12
    slope = fsum((i - center) * (p - mean) for i, p in enumerate(prices)) / sum_squares
    residuals = [p - mean - slope * (i - center) for i, p in enumerate(prices)]
    fitted = mean + slope * center
    predicted = fitted + slope * horizon
    for k in range(1, harmonics + 1):
        c, s = _basis(n, k)
        scale = (1 if 2 * k == n else 2) / n
        a = scale * fsum(r * v for r, v in zip(residuals, c))
        b = scale * fsum(r * v for r, v in zip(residuals, s))
        future = (n - 1 + horizon) % n
        fitted += a * c[-1] + b * s[-1]
        predicted += a * c[future] + b * s[future]
    return fitted, predicted


@dataclass(frozen=True)
class Metrics:
    """Immutable view of one symbol at the last completed interval."""

    end: int = 0
    seconds: int = 0
    prices: tuple = ()
    volumes: tuple = ()
    transactions: tuple = ()

    def advance(self, end, seconds, close, volume, count):
        previous = self if self.seconds == seconds and self.end + seconds == end else Metrics()
        prices = previous.prices
        if close is None and prices:
            close = prices[-1]
        if close is not None:
            prices = (*prices[-(MAX_WINDOW - 1):], close)
        return Metrics(
            end, seconds, prices, (*previous.volumes[-2:], volume), (*previous.transactions[-2:], count)
        )

    def derivatives(self, series):
        if series == "price":
            values = self.prices[-4:]
        elif series == "volume":
            values = self.volumes
        elif series == "transactions":
            values = self.transactions
        else:
            raise ValueError(f"Unknown metric series: {series}")
        result = []
        for order in range(1, 4):
            if order == 1 and series != "price":
                values = [v / self.seconds for v in values]
            else:
                values = [(b - a) / self.seconds for a, b in zip(values, values[1:])]
            result.append(values[-1] if values else None)
        return tuple(result)

    def derivative(self, series, order=1):
        if order not in (1, 2, 3):
            raise ValueError("Derivative order must be 1, 2 or 3")
        value = self.derivatives(series)[order - 1]
        if value is None:
            raise MetricUnavailable()
        return value

    def fourier(self, window=32, harmonics=3, horizon=1):
        window, harmonics, horizon = fourier_parameters(window, harmonics, horizon)
        if len(self.prices) < window:
            raise MetricUnavailable()
        return _fourier(self.prices[-window:], harmonics, horizon)
