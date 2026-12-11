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
    volume = ctx.metrics.volumes
    tr_dt1 = ctx.metrics.derivative(volume, 1)
    tr_dt2 = ctx.metrics.derivative(volume, 2)
    
    prev_tr = volume[-1] - tr_dt1
    if prev_tr == 0:
        outputs['Confidence'] = 1
    else:
        outputs['Confidence'] = tr_dt1/prev_tr
    return tr_dt2 > inputs['Volume Threshold'] and tr_dt1 >= 0
