"""Revo Studio rule. Edit check() and reload rules from File."""

RULE = {'key': 'pump_detection',
 'name': 'Pump Detection',
 'kind': 'Buy',
 'description': 'Custom Python rule.',
 'inputs': {'Trades Multiplier': 0.0},
 'outputs': ('Confidence',),
 'settings': {}}


def check(ctx, inputs, settings, outputs) -> bool:
    # ctx exposes symbol, timestamp, price, previous and entry.
    # Read numeric inputs by name and assign named numeric outputs here.
    outputs['Confidence'] = 0.0
    return False  # TODO: implement your condition
