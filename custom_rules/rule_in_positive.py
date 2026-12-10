"""Revo Studio rule. Edit check() and reload rules from File."""

RULE = {'key': 'in_positive',
 'name': 'In Positive',
 'kind': 'Sell',
 'uses_metrics': True,
 'description': 'Custom Python rule.',
 'inputs': {'In': 0.0},
 'outputs': (),
 'settings': {}}


def check(ctx, inputs, settings, outputs) -> bool:
    # ctx also exposes symbol, timestamp, price, previous and entry.
    # ctx.metrics.derivative(ctx.metrics.prices, 1) reads the price slope.
    # ctx.metrics.fourier(ctx.metrics.prices).prediction is a tuple of future prices.
    # Read numeric inputs by name and assign named numeric outputs here.
    return inputs['In'] > 0
