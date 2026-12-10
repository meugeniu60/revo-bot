"""Rule definitions and Python plug-ins. This module has no UI dependencies."""

import math
import operator
import re
import runpy
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .indicators import FOURIER_DEFAULTS, MetricUnavailable, Metrics


@dataclass(frozen=True)
class Context:
    symbol: str
    timestamp: float
    price: float
    previous: float
    entry: float = 0.0
    metrics: Metrics = Metrics()
    intervals: dict = field(default_factory=dict)

    def at_interval(self, minutes=0):
        """Return the snapshot at a source's requested UTC interval."""
        if not minutes or minutes * 60 == self.metrics.seconds:
            return self.metrics
        return self.intervals.get(minutes, Metrics())


@dataclass
class Rule:
    key: str
    name: str
    kind: str
    description: str
    inputs: dict[str, float | None]
    outputs: tuple[str, ...]
    settings: dict[str, float]
    check: Callable
    uses_metrics: bool = False
    input_types: dict = field(default_factory=dict)
    output_types: dict = field(default_factory=dict)
    listed: bool = True

    def __post_init__(self):
        for ports, types in ((self.inputs, self.input_types), (self.outputs, self.output_types)):
            if any(name not in ports or kind not in ("scalar", "series", "harmonics") for name, kind in types.items()):
                raise ValueError(f"{self.name} declares an unknown port or port type")


def variable(field_name, as_series):
    def read(ctx, inputs, settings, outputs):
        if field_name == "prices" and not as_series:
            outputs["Value"] = ctx.price
            return True
        snapshot = ctx.at_interval(settings.get("Interval min", 0))
        values = getattr(snapshot, field_name)
        if not values:
            raise MetricUnavailable()
        if as_series:
            outputs["Series"] = values
        else:
            outputs["Value"] = values[-1]
        return True
    return read


def series_derivatives(ctx, inputs, settings, outputs):
    outputs.update(zip(("First", "Second", "Third"), ctx.metrics.derivatives(inputs["Series"])))
    return True


def series_fourier(ctx, inputs, settings, outputs):
    result = ctx.metrics.fourier(inputs["Series"], settings["Window"], settings["Harmonics"], settings["Horizon"])
    outputs.update(Approximation=result.fitted, Harmonics=result.harmonics, Prediction=result.prediction)
    return True


def series_item(ctx, inputs, settings, outputs):
    index = settings["Index"]
    if int(index) != index:
        raise ValueError("Index must be a whole number")
    try:
        outputs["Value"] = inputs["Series"][int(index)]
    except IndexError:
        raise MetricUnavailable()
    return True


def harmonic_item(ctx, inputs, settings, outputs):
    rank = settings["Rank"]
    if int(rank) != rank or rank < 1:
        raise ValueError("Rank must be a positive whole number")
    try:
        component = inputs["Harmonics"][int(rank) - 1]
    except IndexError:
        raise MetricUnavailable()
    outputs.update(zip(("Amplitude", "Wavelength", "Phase"), component))
    return True


def derivative_check(series):
    def calculate(ctx, inputs, settings, outputs):
        outputs.update(zip(("First", "Second", "Third"), ctx.metrics.derivatives(series)))
        return True

    return calculate


def fourier_price(ctx, inputs, settings, outputs):
    outputs["Approximation"], outputs["Prediction"] = ctx.metrics.fourier(
        settings["Window"], settings["Harmonics"], settings["Horizon"]
    )
    return True


def momentum(ctx, inputs, settings, outputs):
    outputs["Change %"] = (ctx.price / ctx.previous - 1) * 100
    return outputs["Change %"] >= inputs["Minimum %"]


def price_floor(ctx, inputs, settings, outputs):
    outputs["Price"] = ctx.price
    return ctx.price >= inputs["Minimum"]


def price_ceiling(ctx, inputs, settings, outputs):
    outputs["Price"] = ctx.price
    return ctx.price <= inputs["Maximum"]


def take_profit(ctx, inputs, settings, outputs):
    return ctx.price >= ctx.entry * (1 + settings["Target %"] / 100)


def stop_loss(ctx, inputs, settings, outputs):
    return ctx.price <= ctx.entry * (1 - settings["Loss %"] / 100)


def math_check(operation):
    def calculate(ctx, inputs, settings, outputs):
        outputs["Result"] = operation(inputs["A"], inputs["B"])
        return True

    return calculate


def builtins():
    rules = [
        Rule(
            "momentum",
            "Price momentum",
            "Buy",
            "Change since the previous quote.",
            {"Minimum %": 0.05},
            ("Change %",),
            {},
            momentum,
        ),
        Rule(
            "floor",
            "Price floor",
            "Buy",
            "Market price above a minimum.",
            {"Minimum": 1},
            ("Price",),
            {},
            price_floor,
        ),
        Rule(
            "ceiling",
            "Price ceiling",
            "Buy",
            "Market price below a maximum.",
            {"Maximum": 100},
            ("Price",),
            {},
            price_ceiling,
        ),
        Rule(
            "profit",
            "Take profit",
            "Sell",
            "Exit at a target percentage gain.",
            {},
            (),
            {"Target %": 3},
            take_profit,
        ),
        Rule("loss", "Stop loss", "Sell", "Exit at a percentage loss.", {}, (), {"Loss %": 2}, stop_loss),
    ]
    for key, name, description, op, second in (
        ("add", "Addition", "A + B", operator.add, 0),
        ("multiply", "Multiplication", "A × B", operator.mul, 1),
        ("divide", "Division", "A ÷ B", operator.truediv, 1),
        ("power", "Exponent", "A raised to the power B", math.pow, 2),
        ("log", "Logarithm", "Logarithm of A in base B", math.log, 10),
    ):
        rules.append(
            Rule(key, name, "Math", description, {"A": 1, "B": second}, ("Result",), {}, math_check(op))
        )
    for series, name, unit in (("price", "Price", "USD"), ("volume", "Volume", "base units"),
                               ("transactions", "Transaction", "executed trades")):
        rules.append(Rule(f"{series}_derivatives", f"{name} derivatives", "Math",
                          f"First, second and third derivatives in {unit} per s, s² and s³.",
                          {}, ("First", "Second", "Third"), {}, derivative_check(series), True, listed=False))
    rules.append(Rule("fourier_price", "Fourier price", "Math",
                      "Fitted price and forecast in USD. Window and horizon are in completed intervals.",
                      {}, ("Approximation", "Prediction"), FOURIER_DEFAULTS.copy(), fourier_price, True, listed=False))
    for key, name, attr in (("price", "Price", "prices"), ("transactions", "Transactions", "transactions"),
                            ("volume", "Volume", "volumes")):
        detail = {"price": "Current evaluation price.", "transactions": "Trades in the last closed interval.",
                  "volume": "Base units traded in the last closed interval."}[key]
        rules.append(Rule(key, name, "Variables", detail, {}, ("Value",), {}, variable(attr, False), key != "price"))
        rules.append(Rule(key + "_series", name + " (Series)", "Variables",
                          "Completed interval history. Set Interval min to 0 for the strategy default.",
                          {}, ("Series",), {"Interval min": 0}, variable(attr, True), True,
                          output_types={"Series": "series"}))
    rules.extend((
        Rule("derivative", "Derivative", "Math", "Backward differences per second at the source interval.",
             {"Series": None}, ("First", "Second", "Third"), {}, series_derivatives, input_types={"Series": "series"}),
        Rule("fourier", "Fourier", "Math", "Fit the input series and project its strongest harmonics forward.",
             {"Series": None}, ("Approximation", "Harmonics", "Prediction"), FOURIER_DEFAULTS.copy(), series_fourier,
             input_types={"Series": "series"}, output_types={"Harmonics": "harmonics", "Prediction": "series"}),
        Rule("series_item", "Series value", "Math", "Read a sample by index. 0 is first and -1 is last.",
             {"Series": None}, ("Value",), {"Index": -1}, series_item, input_types={"Series": "series"}),
        Rule("harmonic_item", "Harmonic details", "Math", "Read a component by amplitude rank, starting at 1.",
             {"Harmonics": None}, ("Amplitude", "Wavelength", "Phase"), {"Rank": 1}, harmonic_item,
             input_types={"Harmonics": "harmonics"}),
    ))
    return {r.key: r for r in rules}


def load_rules(folder):
    registry = builtins()
    errors = []
    for path in sorted(Path(folder).glob("*.py")):
        try:
            data = runpy.run_path(str(path))
            rule = Rule(**data["RULE"], check=data["check"])
            if rule.key in registry or rule.kind not in ("Buy", "Sell"):
                raise ValueError("Invalid or duplicate rule key")
            if rule.kind == "Sell" and (rule.inputs or rule.outputs):
                raise ValueError("Sell rules only accept settings")
            if not callable(rule.check):
                raise ValueError("The check must be a function")
            registry[rule.key] = rule
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
    return registry, errors


def create_rule(folder, name, kind, inputs, outputs, registry):
    name = name.strip()
    key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if not key or key in registry or any(r.name.casefold() == name.casefold() for r in registry.values()):
        raise ValueError("Choose a unique rule name containing letters or numbers.")
    if kind not in ("Buy", "Sell") or (kind == "Sell" and (inputs or outputs)):
        raise ValueError("Sell rules have no numeric ports.")
    for ports in (inputs, outputs):
        if any(not p.strip() for p in ports) or len(ports) != len(set(ports)):
            raise ValueError("Give each port on the same side a unique, nonempty name.")
    spec = {
        "key": key,
        "name": name,
        "kind": kind,
        "uses_metrics": True,
        "description": "Custom Python rule.",
        "inputs": dict.fromkeys(inputs, 0.0),
        "outputs": tuple(outputs),
        "settings": {},
    }
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rule_{key}.py"
    from pprint import pformat

    with path.open("x", encoding="utf-8") as file:
        file.write('"""Revo Studio rule. Edit check() and reload rules from File."""\n\n')
        file.write(f"RULE = {pformat(spec, sort_dicts=False)}\n\n\n")
        file.write(
            "def check(ctx, inputs, settings, outputs) -> bool:\n"
            "    # ctx also exposes symbol, timestamp, price, previous and entry.\n"
            "    # ctx.metrics.derivative(ctx.metrics.prices, 1) reads the price slope.\n"
            "    # ctx.metrics.fourier(ctx.metrics.prices).prediction is a tuple of future prices.\n"
            "    # Read numeric inputs by name and assign named numeric outputs here.\n"
        )
        for port in outputs:
            file.write(f"    outputs[{port!r}] = 0.0\n")
        file.write("    return False  # TODO: implement your condition\n")
    return path
