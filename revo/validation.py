"""Revolut retail exchange fee estimates (USD), validation settings and progress."""

import time
from dataclasses import dataclass
from math import fsum, isfinite


FEE_SOURCE = "https://www.revolut.com/ro-RO/legal/exchangingcryptocurrenciespersonalfees/"
# Linked local-currency PDF, USD table (effective 24 March 2025), checked 11 Dec 2026:
# https://cdn.revolut.com/terms_and_conditions/pdf/crypto_minimum_fees_local_currency_f3d04376_1.0.0_1766757154_en.pdf
PLANS = ("Standard", "Plus", "Premium", "Metal", "Ultra")
PLAN_RATES = dict(zip(PLANS, (0.0149, 0.0149, 0.0099, 0.0099, 0.0049)))
MINIMUM_FEES = (
    # Exclusive upper bound, Standard/Plus, Premium/Metal, Ultra (USD).
    (5, 0.99, 0.99, 0.99),
    (25, 1.49, 0.99, 0.99),
    (50, 1.99, 0.99, 0.99),
    (100, 1.99, 1.49, 0.99),
    (150, 2.49, 1.49, 0.99),
    (200, 2.99, 1.99, 0.99),
)


def exchange_fee(amount, plan):
    """Ordinary fiat/crypto exchange fee, excluding account-level fair usage.

    The minimum is a floor, not an additional fixed charge. At exactly $200
    the PDF switches to the percentage rate. Stablecoin-specific pricing and
    retail spreads are outside this ordinary-crypto estimate.
    """
    if plan not in PLANS:
        raise ValueError("Choose a supported Revolut banking plan.")
    if not isfinite(amount) or amount < 0:
        raise ValueError("Transaction value must be finite and non-negative.")
    if amount < 2:
        return amount * 0.5
    column = 1 if plan in ("Standard", "Plus") else 2 if plan in ("Premium", "Metal") else 3
    minimum = next((row[column] for row in MINIMUM_FEES if amount < row[0]), 0.0)
    return max(minimum, amount * PLAN_RATES[plan])


@dataclass(frozen=True)
class ValidationSettings:
    risk: float = 100.0
    plan: str = "Standard"

    def __post_init__(self):
        if not isfinite(self.risk) or self.risk <= 0:
            raise ValueError("Enter a positive, finite USD amount for R.")
        if self.plan not in PLANS:
            raise ValueError("Choose a supported Revolut banking plan.")

    @property
    def buy_fee(self):
        return exchange_fee(self.risk, self.plan)

    def sale(self, price_multiplier):
        gross = (self.risk - self.buy_fee) * price_multiplier
        fee = exchange_fee(gross, self.plan)
        return gross - fee, fee


def calculate_profit(result, settings, risk):
    """Reprice each recorded trade: nonlinear brackets prohibit scaling R totals."""
    scenario = ValidationSettings(risk, settings.plan)
    realized, sell_fees = [], []
    for multiplier in result["closed_multipliers"]:
        proceeds, fee = scenario.sale(multiplier)
        realized.append(proceeds - risk)
        sell_fees.append(fee)
    try:
        unrealized = fsum((risk - scenario.buy_fee) * multiplier - risk
                          for multiplier in result["active_multipliers"])
        realized = fsum(realized)
        values = dict(realized=realized, unrealized=unrealized, total=realized + unrealized,
                      buy_fees=scenario.buy_fee * (result["active"] + result["closed"]),
                      sell_fees=fsum(sell_fees))
    except OverflowError:
        raise ValueError("R is too large to calculate a finite result.") from None
    if not all(isfinite(value) for value in values.values()):
        raise ValueError("R is too large to calculate a finite result.")
    return values


class ValidationProgress:
    """Approximate overall work: half candle loading, half chronological replay.

    Network pagination is variable, so ETA is an elapsed-time estimate, not
    a deadline. Heartbeats during trade paging include time spent waiting on I/O.
    """

    def __init__(self, emit, clock=time.monotonic):
        self.emit, self.clock = emit, clock
        self.started = clock()
        self.fraction = 0.0
        self.message = "Connecting to market"
        self.last_emit = float("-inf")

    def update(self, fraction=None, message=None, force=False):
        now = self.clock()
        if fraction is not None:
            self.fraction = max(self.fraction, min(0.999, fraction))
        if message is not None:
            self.message = message
        if force or now - self.last_emit >= 0.25:
            elapsed = max(0, now - self.started)
            eta = elapsed * (1 - self.fraction) / self.fraction if self.fraction else None
            self.emit("validation_progress", dict(fraction=self.fraction, elapsed=elapsed,
                                                  eta=eta, message=self.message))
            self.last_emit = now
