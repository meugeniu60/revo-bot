"""Causal indicators over consecutive, completed UTC trade intervals."""

from dataclasses import dataclass
from functools import lru_cache
from math import atan2, cos, fsum, hypot, isfinite, sin, tau
from typing import NamedTuple


INTERVALS = (1, 5, 15, 60, 1440)  # minutes
MAX_WINDOW = 256
FOURIER_DEFAULTS = {"Window": 32, "Harmonics": 3, "Horizon": 1}


class MetricUnavailable(Exception):
    """This rule needs data that is not available at the evaluation timestamp."""


class Series(tuple):
    """Uniformly sampled numeric tuple with a sample period in seconds."""

    def __new__(cls, values, seconds):
        if not isfinite(seconds) or seconds <= 0:
            raise ValueError("A series needs a positive sample period in seconds")
        series = super().__new__(cls, values)
        if not all(isfinite(x) for x in series):
            raise ValueError("Series samples must be finite")
        object.__setattr__(series, "seconds", seconds)
        return series

    def __setattr__(self, name, value):
        raise AttributeError("Series are read-only")

    def __delattr__(self, name):
        raise AttributeError("Series are read-only")

    def __getitem__(self, index):
        value = super().__getitem__(index)
        if isinstance(index, slice):
            return Series(value, self.seconds * abs(index.step or 1))
        return value


class Harmonic(NamedTuple):
    amplitude: float
    wavelength: float  # seconds per cycle
    phase: float  # radians in cos(2*pi*t/wavelength + phase), t=0 at first window sample


class FourierResult(NamedTuple):
    fitted: float
    harmonics: tuple
    prediction: Series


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
def _fourier(prices, harmonics, horizon, seconds, strongest):
    n = len(prices)
    center = (n - 1) / 2
    mean = fsum(prices) / n
    sum_squares = n * (n * n - 1) / 12
    slope = fsum((i - center) * (p - mean) for i, p in enumerate(prices)) / sum_squares
    residuals = [p - mean - slope * (i - center) for i, p in enumerate(prices)]
    components = []
    for k in range(1, (n // 2 if strongest else harmonics) + 1):
        c, s = _basis(n, k)
        scale = (1 if 2 * k == n else 2) / n
        a = scale * fsum(r * v for r, v in zip(residuals, c))
        b = scale * fsum(r * v for r, v in zip(residuals, s))
        components.append((hypot(a, b), k, a, b))
    if strongest:
        components.sort(key=lambda component: -component[0])
    selected = components[:harmonics]
    raw = tuple(Harmonic(amp, n * seconds / k, atan2(-b, a)) for amp, k, a, b in selected)
    values = [mean + slope * (center + step) for step in range(horizon + 1)]
    for _, k, a, b in selected:
        c, s = _basis(n, k)
        for step in range(horizon + 1):
            index = (n - 1 + step) % n
            values[step] += a * c[index] + b * s[index]
    return FourierResult(values[0], raw, Series(values[1:], seconds))


def _sampled(series, seconds):
    if not isinstance(series, tuple):
        raise TypeError("Pass a tuple of uniformly spaced samples")
    if isinstance(series, Series):
        return series
    if not seconds:
        raise MetricUnavailable()
    return Series(series, seconds)


def derivatives(series, seconds=1):
    series = _sampled(series, seconds)
    period = series.seconds
    values = series[-4:]
    result = []
    for _ in range(3):
        values = tuple((b - a) / period for a, b in zip(values, values[1:]))
        result.append(values[-1] if values else None)
    return tuple(result)


def fourier(series, window=32, harmonics=3, horizon=1, *, seconds=1):
    series = _sampled(series, seconds)
    window, harmonics, horizon = fourier_parameters(window, harmonics, horizon)
    if len(series) < window:
        raise MetricUnavailable()
    return _fourier(series[-window:], harmonics, horizon, series.seconds, True)


@dataclass(frozen=True)
class Metrics:
    """Immutable view of one symbol at the last completed interval."""

    end: int = 0
    seconds: int = 0
    prices: tuple = ()
    volumes: tuple = ()
    transactions: tuple = ()

    def __post_init__(self):
        if self.seconds:
            for name in ("prices", "volumes", "transactions"):
                object.__setattr__(self, name, Series(getattr(self, name), self.seconds))

    def advance(self, end, seconds, close, volume, count):
        previous = self if self.seconds == seconds and self.end + seconds == end else Metrics()
        prices = previous.prices
        if close is None and prices:
            close = prices[-1]
        if close is not None:
            prices = (*prices, close)[-MAX_WINDOW:]
        return Metrics(
            end, seconds, prices, (*previous.volumes, volume)[-MAX_WINDOW:],
            (*previous.transactions, count)[-MAX_WINDOW:] if count is not None else ()
        )

    def derivatives(self, series):
        if isinstance(series, tuple):
            return derivatives(series, self.seconds)
        # Older plug-ins name the source. Their activity derivatives start with the interval rate.
        if series == "price":
            values = self.prices[-4:]
        elif series == "volume":
            values = self.volumes[-3:]
        elif series == "transactions":
            values = self.transactions[-3:]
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

    def fourier(self, series=None, *args, **kwargs):
        if isinstance(series, tuple):
            return fourier(series, *args, seconds=self.seconds, **kwargs)
        if series is not None:
            args = (series, *args)
        return self._legacy_fourier(*args, **kwargs)

    def _legacy_fourier(self, window=32, harmonics=3, horizon=1):
        window, harmonics, horizon = fourier_parameters(window, harmonics, horizon)
        if len(self.prices) < window:
            raise MetricUnavailable()
        result = _fourier(self.prices[-window:], harmonics, horizon, self.seconds or 1, False)
        return result.fitted, result.prediction[-1]
