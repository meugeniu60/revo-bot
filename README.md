# Revo Studio

A Python desktop workspace for building trading rules, paper trading on Revolut X quotes, and replaying strategies against historical prices. The application uses Python 3.10+ and Tkinter. It requires no API key or third-party Python packages.

## Run

From the project directory on Windows, run:

```powershell
py main.py
```

The planner opens with an editable example strategy. **Start** connects to the public feed, and **Stop** finishes the current run. The console records feed errors, trades, and worker state changes. **View** opens or hides tabs, the toolbox, the console, and the bot control.

## Build a strategy

- Drag a toolbox card onto the grid. Expand its chevron to edit defaults before dropping it. Expand a placed block to edit that instance. Drag a block by its title, drag empty grid space to pan, and use the wheel to zoom.
- Connect round ports to pass numeric values. An unconnected numeric input has an editable value. Connect triangular **Next** ports to the triangular input of the next check. Right-click a wire to remove it. Select a block and press **Delete** to remove the block and its wires.
- Each buy chain is an independent entry opportunity. All buy checks in one chain must pass. Any sell check attached to that chain can close its position. A buy chain without a sell check holds the position indefinitely.
- **File → New Rule…** creates a Python file in `custom_rules/`. Edit its `check(ctx, inputs, settings, outputs)` function, then select **File → Reload Rules**. Return a single Boolean and write numeric outputs into the supplied dictionary by name. Sell rules may define scalar settings in their Python definition and expose only execution ports.
- The planner autosaves to `.revo-workspace.json`. A run takes a snapshot of the graph. Changes apply on the next Start. Open positions keep the exit graph and parameter values captured at entry.

## Trading and validation

The paper account starts with **$10,000** and buys **$100 per position**, with at most one position per symbol. The adapter polls USD-quoted crypto pairs every five seconds in the EEA region. Set the `REVO_REGION` environment variable to use another supported Revolut X region. Equity markets require a separate provider. [Revolut X API reference](https://developer.revolut.com/docs/api/revolut-x-crypto-exchange)

Live checks use the last trade price. Paper buys fill at the current ask and sells fill at the bid. Returns use portfolio equity marked at the bid. The funds chart shows uninvested cash. Day, week (Monday start), and month returns use UTC calendar boundaries. Click a position to follow its price from entry. The paper account and its charts are checkpointed in `.revo-paper.sqlite3` on fills, periodically, and when stopping.

**File → Validation Run…** accepts a UTC start date and a duration. The worker downloads historical candles for currently quoted USD pairs and replays completed closes in timestamp order. For strategies using quotes alone, periods of up to 31 days use hourly candles. Longer periods use daily candles. Results appear under **Validation** in the regular Status tab. The **Paper** selector returns to the live account. The public endpoint's rate limit means a full-market run can take several minutes.

Validation uses the candle close for both sides of each simulated fill. Results exclude fees, slippage, and delisted markets absent from the current universe. A rule using the previous price compares consecutive observations, so its sampling period differs between live quotes and candle replay.

## Market indicators

Choose **Indicators (min)** in the planner to set the strategy's UTC interval (1, 5, 15, 60 or 1440 minutes, default 5). Drag the following blocks from **Math** and wire their numeric outputs into a rule. The first, second and third derivatives use elapsed seconds.

| Block | Outputs |
| --- | --- |
| Price derivatives | Backward differences of the last execution price, in USD/s, USD/s² and USD/s³. |
| Volume derivatives | Base units traded per second, followed by the first and second differences of that rate per second. |
| Transaction derivatives | Executed market trades per second, followed by the first and second differences of that rate per second. |
| Fourier price | **Approximation** reconstructs the most recent close. **Prediction** projects the same fitted trend and harmonics forward. Both outputs are in USD. |

Fourier settings are whole numbers. **Window** selects 4–256 closes (default 32). **Harmonics** selects the lowest frequency bins, from 1 through half the window rounded down (default 3). **Horizon** selects 1–256 intervals ahead (default 1). The model fits a straight line, applies a discrete Fourier transform to the residuals, and evaluates the retained components at the requested time. With the defaults the window covers 160 minutes and the forecast looks ahead five minutes.

Live and validation runs aggregate regional public executions by trade ID into completed intervals. A fully observed quiet interval contributes zero volume and transactions and carries forward the last known close. A coverage gap restarts warm-up. On a cold start, price derivatives need two, three or four known closes, and Fourier needs its full window. Each check waits only for the outputs it consumes. Paper checkpoints retain the rolling history. Validation starts with fresh history and uses the strategy's interval for execution candles when a connected rule uses metrics. Long validation periods can take time to download all trade pages.

Custom buy and sell rules can request the same data. Newly generated rules already set `"uses_metrics": True` in `RULE`. Add that entry when updating an older plug-in, or set it to `False` for a rule that uses quotes alone. For example, a buy rule can require both a positive forecast and increasing trading activity:

```python
def check(ctx, inputs, settings, outputs):
    fitted, forecast = ctx.metrics.fourier(window=32, harmonics=3, horizon=1)
    return forecast > ctx.price and ctx.metrics.derivative("transactions", 2) > 0
```

`derivative(series, order)` accepts `"price"`, `"volume"` or `"transactions"` and orders 1–3. During warm-up, an unavailable scalar skips the dependent check. Use `ctx.metrics.derivatives(series)` to inspect all three orders individually, with `None` for each unavailable value.

## Extend and test

| Module | Responsibility |
| --- | --- |
| `revo/rules.py` | Rule contract, built-in checks, and custom rule loading |
| `revo/graph.py` | Block graph, connection validation, and strategy evaluation |
| `revo/market.py` | Public quotes, historical candles, and rate limiting |
| `revo/engine.py` | Paper accounting, worker lifecycle, cancellation, and queued events |
| `revo/ledger.py` | Persistent paper account and entry-time exit graphs |
| `revo/ui/` | Planner, portfolio views, console, menus, and dialogs |

Run the regression tests with `py -m unittest discover -s tests -v`. The desktop tests require a working Tk display and use temporary project directories.
