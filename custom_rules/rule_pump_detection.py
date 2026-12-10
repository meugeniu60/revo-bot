"""Revo Studio rule. Edit check() and reload rules from File."""

RULE = {'key': 'pump_detection',
 'name': 'Pump Detection',
 'kind': 'Buy',
 'description': 'Custom Python rule.',
 'inputs': {'Trades Threshold': 0.0},
 'outputs': ('Confidence',),
 'settings': {}}


def check(ctx, inputs, settings, outputs) -> bool:
    # ctx exposes symbol, timestamp, price, previous and entry.
    # Read numeric inputs by name and assign named numeric outputs here.
    transactions = ctx.metrics.transactions
    tr_dt1 = ctx.metrics.derivative(transactions, 1)
    tr_dt2 = ctx.metrics.derivative(transactions, 2)
    
    prev_tr = transactions[-1] - tr_dt1
    outputs['Confidence'] = tr_dt1/prev_tr
    return tr_dt2 > inputs['Trades Threshold'] and tr_dt1 > 0
